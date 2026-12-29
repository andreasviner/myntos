"""Pass-2 deep audit regression tests for oppgjor, webhooks, notifications, and meldinger."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import cast
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.models import (
    DocumentKind,
    RequiredApproverRole,
    RuleDocumentKind,
)
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import BankConsent, BankConsentStatus
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger import dimensions, parties
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Company, CompanyBankAccount, PartyType
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.notifications import (
    email_reminders,
    mva_threshold,
    psd2_planned_payments,
    transport,
)
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications.errors import InvalidPushDeviceError
from myntos.domain.notifications.models import (
    ApnsEnvironment,
    PushDevice,
    PushPlatform,
)
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from myntos.domain.oppgjor.parsers import parse_settlement_csv
from myntos.domain.oppgjor.zreport import (
    ZReportPayload,
    ZReportPaymentLine,
    ZReportPaymentMethod,
    ZReportSaleLine,
    book_z_report,
)
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.domain.webhooks import delivery as webhook_delivery
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.models import WebhookDelivery
from myntos.domain.webhooks.ssrf import build_ssrf_transport, validate_webhook_url
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

OSLO = ZoneInfo("Europe/Oslo")
THIS_YEAR = utc_now().year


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
# 1. Cross-part handoff: notify_attestering_request multi-rule & tightened parity
# ---------------------------------------------------------------------------


def test_notify_attestering_request_evaluates_live_multi_rule_and_tightened_policies(
    client: TestClient, database_url: str
) -> None:
    reg_owner = register(client, email="att-owner@example.no", full_name="Owner Att")
    owner_uid = int(reg_owner["user"]["id"])
    company_id = int(create_company(client, _org_id(reg_owner), name="Att Multi AS")["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_admin = register(client, email="att-admin@example.no", full_name="Admin Att")
    admin_uid = int(reg_admin["user"]["id"])

    write(client, "POST", "/api/v1/auth/logout")
    reg_member = register(client, email="att-member@example.no", full_name="Member Att")
    member_uid = int(reg_member["user"]["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                db.add(
                    CompanyMembership(
                        company_id=company_id,
                        user_id=admin_uid,
                        role=OrganizationRole.ADMIN.value,
                    )
                )
                db.add(
                    CompanyMembership(
                        company_id=company_id,
                        user_id=member_uid,
                        role=OrganizationRole.MEMBER.value,
                    )
                )
                owner = await db.get(User, owner_uid)
                admin = await db.get(User, admin_uid)
                member = await db.get(User, member_uid)
                comp = await db.get(Company, company_id)
                assert owner and admin and member and comp

                for idx, usr in enumerate((owner, admin, member), start=1):
                    await notifications_service.register_device(
                        db,
                        usr,
                        installation_id=f"att-multi-dev-{idx:02d}",
                        platform=PushPlatform.IOS,
                        expo_push_token=f"ExponentPushToken[attMultiTok0000{idx}]",
                    )

                sup = await parties.create_party(
                    db,
                    company=comp,
                    party_type=PartyType.LEVERANDOR,
                    name="Stor Leverandør AS",
                )

                # Create a dimension value to test dimension-scoped rule matching too.
                dim_type = await dimensions.create_dimension(
                    db, company=comp, code="AVD", description="Avdeling"
                )
                dim_val = await dimensions.create_value(
                    db, company=comp, dimension_pk=dim_type.id, value="DRIFT", description="Drift"
                )

                # Case 1: Lenient ADMIN rule exists when invoice is submitted,
                # then OWNER adds a stricter OWNER rule before push runs.
                r_admin = await attestering_service.create_rule(
                    db,
                    comp,
                    owner,
                    attestering_service.RuleCreateInput(
                        name="Admin standard",
                        priority=20,
                        document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                        min_amount=Decimal("500.00"),
                        required_role=RequiredApproverRole.ADMIN,
                    ),
                    actor_role=OrganizationRole.OWNER,
                )
                inv1 = await leverandor_service.register_supplier_invoice(
                    db,
                    company=comp,
                    party_id=sup.id,
                    invoice_number="M-100",
                    invoice_date=date(THIS_YEAR, 3, 1),
                    due_date=date(THIS_YEAR, 3, 31),
                    description="Kontor",
                    lines=[
                        leverandor_service.SupplierInvoiceLineInput(
                            type_code="kontorrekvisita",
                            gross_amount=Decimal("2000.00"),
                            tax_code="1",
                            dimension_value_ids=(dim_val.id,),
                        )
                    ],
                    created_by_user_id=member.id,
                )
                req1 = await attestering_service.submit_for_approval(
                    db,
                    comp,
                    member,
                    role=OrganizationRole.MEMBER,
                    document_kind=DocumentKind.LEVERANDORFAKTURA,
                    document_id=inv1.id,
                )
                assert req1.matched_rule_id == r_admin.id

                # Tighten policy with a dimension-scoped OWNER rule AFTER submission.
                r_owner_dim = await attestering_service.create_rule(
                    db,
                    comp,
                    owner,
                    attestering_service.RuleCreateInput(
                        name="Eier på Drift",
                        priority=10,
                        document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                        min_amount=Decimal("1000.00"),
                        dimension_value_id=dim_val.id,
                        required_role=RequiredApproverRole.OWNER,
                    ),
                    actor_role=OrganizationRole.OWNER,
                )
                await db.commit()

                pushed: list[int] = []

                async def capture_sender(
                    device: PushDevice, _payload: PushPayload, _settings: Settings
                ) -> DeliveryOutcome:
                    pushed.append(device.user_id)
                    return DeliveryOutcome(sent=True, provider="test")

                transport.set_sender_override(capture_sender)
                try:
                    await notifications_service.notify_attestering_request(
                        db, company_id=company_id, request_id=req1.id
                    )
                    # Only OWNER is eligible under the tightened dimension rule (not ADMIN!).
                    assert pushed == [owner_uid]

                    # Case 2: Multi-rule union of designated MEMBER rule + OWNER rule
                    # requires 2 steps: both member and owner are eligible for step 1,
                    # while unrelated admin is NOT.
                    await attestering_service.create_rule(
                        db,
                        comp,
                        owner,
                        attestering_service.RuleCreateInput(
                            name="Utpekt medlem",
                            priority=15,
                            document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                            min_amount=Decimal("1000.00"),
                            party_id=sup.id,
                            required_role=RequiredApproverRole.MEMBER,
                            approver_user_id=member_uid,
                        ),
                        actor_role=OrganizationRole.OWNER,
                    )
                    inv2 = await leverandor_service.register_supplier_invoice(
                        db,
                        company=comp,
                        party_id=sup.id,
                        invoice_number="M-101",
                        invoice_date=date(THIS_YEAR, 3, 2),
                        due_date=date(THIS_YEAR, 3, 31),
                        description="Felles godkjenning",
                        lines=[
                            leverandor_service.SupplierInvoiceLineInput(
                                type_code="kontorrekvisita",
                                gross_amount=Decimal("3000.00"),
                                tax_code="1",
                                dimension_value_ids=(dim_val.id,),
                            )
                        ],
                        created_by_user_id=admin.id,
                    )
                    req2 = await attestering_service.submit_for_approval(
                        db,
                        comp,
                        admin,
                        role=OrganizationRole.ADMIN,
                        document_kind=DocumentKind.LEVERANDORFAKTURA,
                        document_id=inv2.id,
                    )
                    await db.commit()

                    pushed.clear()
                    await notifications_service.notify_attestering_request(
                        db, company_id=company_id, request_id=req2.id, exclude_user_id=admin_uid
                    )
                    assert set(pushed) == {owner_uid, member_uid}

                    # Case 3: Withdrawn request or reversed invoice must send zero pushes.
                    await attestering_service.withdraw_request(
                        db, comp, admin, req2.id, role=OrganizationRole.ADMIN
                    )
                    await db.commit()

                    # Use a new request_id check on withdrawn req2 and reversed inv3.
                    pushed.clear()
                    sent_withdrawn = await notifications_service.notify_attestering_request(
                        db, company_id=company_id, request_id=req2.id
                    )
                    assert sent_withdrawn == 0
                    assert pushed == []

                    inv3 = await leverandor_service.register_supplier_invoice(
                        db,
                        company=comp,
                        party_id=sup.id,
                        invoice_number="M-102",
                        invoice_date=date(THIS_YEAR, 3, 3),
                        due_date=date(THIS_YEAR, 3, 31),
                        description="Reversert",
                        lines=[
                            leverandor_service.SupplierInvoiceLineInput(
                                type_code="kontorrekvisita",
                                gross_amount=Decimal("1500.00"),
                                tax_code="1",
                            )
                        ],
                        created_by_user_id=member.id,
                    )
                    req3 = await attestering_service.submit_for_approval(
                        db,
                        comp,
                        member,
                        role=OrganizationRole.MEMBER,
                        document_kind=DocumentKind.LEVERANDORFAKTURA,
                        document_id=inv3.id,
                    )
                    await leverandor_service.reverse_supplier_invoice(
                        db, company=comp, supplier_invoice_id=inv3.id
                    )
                    await db.commit()

                    pushed.clear()
                    sent_rev = await notifications_service.notify_attestering_request(
                        db, company_id=company_id, request_id=req3.id
                    )
                    assert sent_rev == 0
                    assert pushed == []
                    _ = r_owner_dim
                finally:
                    transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 2. Oppgjor: computed overflow, NUL-bytes, filename sanitization, post-lock refresh
# ---------------------------------------------------------------------------


def test_oppgjor_computed_decimal_overflow_and_nul_bytes_return_422(client: TestClient) -> None:
    reg = register(client, email="oppgjor-p2@example.no", full_name="Oppgjor P2")
    cid = int(create_company(client, _org_id(reg), name="Oppgjor P2 AS")["id"])

    # 1. Two valid payment lines whose sum overflows MAX_DECIMAL_EXPONENT (15) -> 422, never 500.
    big = "9999999999999999.00"  # adjusted() == 15 (passes single-line check)
    res_z = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json={
            "settlement_date": f"{THIS_YEAR}-02-10",
            "sales_lines": [{"tax_code": "3", "gross_amount": "100.00"}],
            "payment_lines": [
                {"method": "kontant", "amount": big},
                {"method": "bankkort", "amount": big},
            ],
            "variance_reason": "Stor differanse",
        },
    )
    assert res_z.status_code == 422, res_z.text
    assert res_z.json()["code"] == "invalid_amount"

    # 2. Settlement where refunds + fees overflows net_payout -> 422 invalid_amount, never 500.
    res_s = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": "vipps",
            "settlement_reference": "V-OVERFLOW",
            "settlement_date": f"{THIS_YEAR}-02-10",
            "gross_sales": "0.00",
            "refunds": big,
            "fees": big,
            "tax_code": "3",
        },
    )
    assert res_s.status_code == 422, res_s.text
    assert res_s.json()["code"] == "invalid_amount"

    # 3. NUL bytes in Z-report and settlement fields return 422 invalid_oppgjor.
    res_z_nul = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
        json={
            "settlement_date": f"{THIS_YEAR}-02-10",
            "z_number": "Z-1\x00bad",
            "description": "Test",
            "sales_lines": [{"tax_code": "3", "gross_amount": "100.00"}],
            "payment_lines": [{"method": "kontant", "amount": "100.00"}],
        },
    )
    assert res_z_nul.status_code == 422, res_z_nul.text
    assert res_z_nul.json()["code"] == "invalid_oppgjor"

    res_s_nul = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": "vipps",
            "settlement_reference": "V-1",
            "settlement_date": f"{THIS_YEAR}-02-10",
            "gross_sales": "100.00",
            "refunds": "0.00",
            "fees": "2.00",
            "tax_code": "3",
            "description": "Bad\x00Desc",
        },
    )
    assert res_s_nul.status_code == 422, res_s_nul.text
    assert res_s_nul.json()["code"] == "invalid_oppgjor"

    # 4. CSV upload with NUL and Windows path in filename strips control chars safely.
    csv_no_ref = (
        b"SettlementDate;TransactionType;Amount;Fee;NetAmount;Currency\n"
        b"14.01.2026;Sale;500,00;10,00;490,00;NOK\n"
    )
    parsed = parse_settlement_csv(
        csv_no_ref, provider="vipps", filename="C:\\fakepath\\vipps\x00\x07report.csv"
    )
    assert "\x00" not in parsed.settlement_reference
    assert "\\" not in parsed.settlement_reference
    assert parsed.settlement_reference == "vippsreport"


def test_book_z_report_reloads_account_state_after_lock(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deactivating an account concurrently before lock acquisition must not use stale cache."""
    reg = register(client, email="oppgjor-lock@example.no", full_name="Oppgjor Lock")
    cid = int(create_company(client, _org_id(reg), name="Oppgjor Lock AS")["id"])
    uid = int(reg["user"]["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                comp = await db.get(Company, cid)
                user = await db.get(User, uid)
                assert comp and user

                from myntos.domain.oppgjor import common as oppgjor_common
                from myntos.domain.oppgjor import zreport as zreport_mod

                orig_lock = oppgjor_common.lock_company_for_oppgjor

                async def lock_with_concurrent_deactivate(
                    sess: AsyncSession, company: Company, settlement_date: date
                ) -> None:
                    # Simulate another transaction deactivating account 1900 between
                    # pre-lock preview validation and acquiring the company lock.
                    async with sessions() as other_db:
                        acc = await other_db.scalar(
                            select(Account).where(
                                Account.company_id == company.id,
                                Account.account_number == "1900",
                            )
                        )
                        assert acc is not None
                        acc.is_active = False
                        await other_db.commit()
                    await orig_lock(sess, company, settlement_date)

                monkeypatch.setattr(
                    zreport_mod, "lock_company_for_oppgjor", lock_with_concurrent_deactivate
                )

                payload = ZReportPayload(
                    settlement_date=date(THIS_YEAR, 2, 10),
                    sales_lines=[ZReportSaleLine(tax_code="3", gross_amount=Decimal("100.00"))],
                    payment_lines=[
                        ZReportPaymentLine(
                            method=ZReportPaymentMethod.KONTANT, amount=Decimal("100.00")
                        )
                    ],
                )
                with pytest.raises(InactiveAccountError):
                    await book_z_report(db, comp, user, payload)
        finally:
            await engine.dispose()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. Webhooks: int32 bounds, NUL bytes, double-dot SSRF, expire_on_commit, prune batching
# ---------------------------------------------------------------------------


def test_webhooks_int32_bounds_nul_bytes_and_double_dot_ssrf(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_webhook_key(monkeypatch)
    reg = register(client, email="wh-p2@example.no", full_name="WH P2")
    cid = int(create_company(client, _org_id(reg), name="WH P2 AS")["id"])

    # 1. Double-dot hostnames rejected at stage 1 and in SSRF transport.
    for bad in ("https://hooks.example.com../hook", "https://hooks..example.com/hook"):
        with pytest.raises(InvalidWebhookUrlError):
            validate_webhook_url(bad)

    # 2. NUL byte in webhook name rejected with 422 invalid_webhook_data.
    bad_name = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Bad\x00Name",
            "url": "https://hooks.example.com/p2",
            "events": ["faktura.utstedt"],
        },
    )
    assert bad_name.status_code == 422, bad_name.text
    assert bad_name.json()["code"] == "invalid_webhook_data"

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Valid Hook",
            "url": "https://hooks.example.com/p2",
            "events": ["faktura.utstedt"],
        },
    )
    assert created.status_code == 201, created.text
    wid = int(created.json()["endpoint"]["id"])

    # 3. Out-of-int32 IDs return 404 (not PG DataError 500); huge offset returns 422.
    huge_id = 2_147_483_648
    assert client.get(f"/api/v1/companies/{cid}/webhooks/{huge_id}/leveringer").status_code == 404
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/webhooks/{huge_id}",
            json={"active": False},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer/{huge_id}/send-pa-nytt",
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer",
            params={"offset": huge_id},
        ).status_code
        == 422
    )

    # 4. NUL byte in query filters returns 200 [] cleanly without hitting PG.
    nul_filter = client.get(
        f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer",
        params={"status": "queued\x00"},
    )
    assert nul_filter.status_code == 200
    assert nul_filter.json() == []


@pytest.mark.asyncio
async def test_ssrf_transport_rejects_double_dot_hostname() -> None:
    transport_obj = build_ssrf_transport()
    async with httpx.AsyncClient(transport=transport_obj, timeout=1.0) as c:
        with pytest.raises(InvalidWebhookUrlError):
            await c.get("https://hooks.example.com../hook")


def test_webhook_schedule_event_expire_on_commit_and_chunked_prune(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_webhook_key(monkeypatch)
    reg = register(client, email="wh-eoc@example.no", full_name="WH EOC")
    cid = int(create_company(client, _org_id(reg), name="WH EOC AS")["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Chunk Hook",
            "url": "https://hooks.example.com/eoc",
            "events": ["faktura.utstedt"],
        },
    )
    assert created.status_code == 201, created.text
    wid = int(created.json()["endpoint"]["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url, expire_on_commit=True)
        try:
            app = cast(FastAPI, client.app)
            fake_req = Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/",
                    "headers": [],
                    "app": app,
                }
            )
            bg = BackgroundTasks()
            async with sessions() as db:
                ids = await webhook_service.schedule_event(
                    db,
                    fake_req,
                    bg,
                    company_id=cid,
                    event_type="faktura.utstedt",
                    resource_type="sales_document",
                    resource_id=123,
                )
                assert len(ids) == 1
                assert len(bg.tasks) == 1

            # Seed 7 finalized deliveries and verify chunked pruning deletes 5 when cap=2.
            monkeypatch.setattr(webhook_delivery, "_PRUNE_DELETE_BATCH_SIZE", 2)
            now = utc_now()
            async with sessions() as db:
                for i in range(7):
                    db.add(
                        WebhookDelivery(
                            company_id=cid,
                            endpoint_id=wid,
                            event_type="faktura.utstedt",
                            event_id=f"00000000-0000-4000-8000-00000000000{i}",
                            payload_json="{}",
                            status="delivered",
                            attempts=1,
                            created_at=now - timedelta(minutes=10 - i),
                        )
                    )
                await db.commit()

            async with sessions() as db:
                pruned = await webhook_service.prune_old_deliveries(
                    db, retention_days=90, max_per_endpoint=2, now=now
                )
                await db.commit()
                # 8 total rows (1 queued + 7 delivered): 6 overflow rows checked,
                # queued row kept, 5 or 6 finalized overflow rows deleted depending on order.
                assert pruned >= 5
        finally:
            await engine.dispose()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 4. Notifications: NUL bytes, platform/APNs-env token clear, MVA test company,
#    PSD2 planned payments mixed issue_date=None, and unsubscribe int32 guard
# ---------------------------------------------------------------------------


def test_notifications_nul_bytes_platform_switch_token_clearing_and_bool_guard(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="notif-p2@example.no", full_name="Notif P2")
    user_id = int(reg["user"]["id"])

    # 1. NUL bytes in device_name or app_version rejected with 422.
    bad_dev = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-nul-0001",
            "platform": "ios",
            "device_name": "iPhone\x00Bad",
            "expo_push_token": "ExponentPushToken[nulDeviceTok12345]",
        },
    )
    assert bad_dev.status_code == 422, bad_dev.text
    assert bad_dev.json()["code"] == "invalid_push_device"

    bad_ver = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-nul-0002",
            "platform": "ios",
            "app_version": "1.0\x00",
            "expo_push_token": "ExponentPushToken[nulDeviceTok12346]",
        },
    )
    assert bad_ver.status_code == 422, bad_ver.text
    assert bad_ver.json()["code"] == "invalid_push_device"

    # 2. DELETE with NUL/invalid installation_id returns 204 cleanly without hitting PG.
    del_bad = write(client, "DELETE", "/api/v1/account/notifications/devices/bad%00install")
    assert del_bad.status_code == 204

    # 3. Switching platform from Android (FCM native token) to iOS (Expo only)
    #    must clear the stale Android native_push_token.
    r1 = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-switch-01",
            "platform": "android",
            "native_push_token": "fcm_token:APA91bFakeAndroidToken99999",
        },
    )
    assert r1.status_code == 200, r1.text

    r2 = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-switch-01",
            "platform": "ios",
            "expo_push_token": "ExponentPushToken[iosAfterSwitch123]",
        },
    )
    assert r2.status_code == 200, r2.text

    # 4. Switching iOS APNs environment (production -> sandbox) without a new
    #    native token must clear the stale production native_push_token.
    r3 = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-switch-01",
            "platform": "ios",
            "expo_push_token": "ExponentPushToken[iosAfterSwitch123]",
            "native_push_token": "abcdef0123456789abcdef0123456789",
            "apns_environment": "production",
        },
    )
    assert r3.status_code == 200, r3.text

    r4 = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "install-switch-01",
            "platform": "ios",
            "expo_push_token": "ExponentPushToken[iosAfterSwitch123]",
            "apns_environment": "sandbox",
        },
    )
    assert r4.status_code == 200, r4.text

    async def _verify_db() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                dev = await db.scalar(
                    select(PushDevice).where(
                        PushDevice.user_id == user_id,
                        PushDevice.installation_id == "install-switch-01",
                    )
                )
                assert dev is not None
                assert dev.platform == PushPlatform.IOS.value
                assert dev.apns_environment == ApnsEnvironment.SANDBOX.value
                assert dev.native_push_token is None
                assert dev.expo_push_token == "ExponentPushToken[iosAfterSwitch123]"
        finally:
            await engine.dispose()

    asyncio.run(_verify_db())

    # 5. Bool value rejected in serialize_supplier_due_hours.
    with pytest.raises(InvalidPushDeviceError):
        notifications_service.serialize_supplier_due_hours([False])

    # 6. Out-of-int32 user_id in signed unsubscribe token is rejected cleanly.
    test_cfg = Settings(environment="test")
    tok = email_reminders.mint_unsubscribe_token(2_147_483_648, settings=test_cfg)
    assert email_reminders.verify_unsubscribe_token(tok, settings=test_cfg) is None


def test_mva_threshold_skips_test_company_and_schedule_survives_expire_on_commit(
    client: TestClient, database_url: str
) -> None:
    reg = register(client, email="mva-p2@example.no", full_name="MVA P2")
    user_id = int(reg["user"]["id"])
    created_co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": _org_id(reg),
            "orgnr": "910000004",
            "name": "MVA P2 AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": False,
        },
    )
    assert created_co.status_code == 201, created_co.text
    cid = int(created_co.json()["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url, expire_on_commit=True)
        try:
            async with sessions() as db:
                usr = await db.get(User, user_id)
                assert usr is not None
                await notifications_service.register_device(
                    db,
                    usr,
                    installation_id="mva-eoc-install-01",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[mvaEocTok1234567]",
                )
                await db.commit()

            app = cast(FastAPI, client.app)
            fake_req = Request(
                {"type": "http", "method": "POST", "path": "/", "headers": [], "app": app}
            )
            bg = BackgroundTasks()
            async with sessions() as db:
                comp = await db.get(Company, cid)
                assert comp is not None
                await mva_threshold.schedule_mva_threshold_push(db, fake_req, bg, company=comp)
                assert len(bg.tasks) == 1

            # Mark as test company -> both notify and schedule skip it.
            async with sessions() as db:
                comp = await db.get(Company, cid)
                assert comp is not None
                comp.is_test = True
                await db.commit()

            bg2 = BackgroundTasks()
            async with sessions() as db:
                comp = await db.get(Company, cid)
                assert comp is not None
                assert await mva_threshold.notify_mva_threshold_for_company(db, company=comp) == 0
                await mva_threshold.schedule_mva_threshold_push(db, fake_req, bg2, company=comp)
                assert len(bg2.tasks) == 0
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_psd2_planned_payments_loads_90d_bank_history_when_any_bill_lacks_issue_date(
    client: TestClient, database_url: str
) -> None:
    """Unbooked EHF with issue_date=None paid before sibling invoice's issue_date is suppressed."""
    reg = register(client, email="psd2-mix@example.no", full_name="PSD2 Mix")
    user_id = int(reg["user"]["id"])
    created_co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": _org_id(reg),
            "orgnr": "910000004",
            "name": "PSD2 Mix AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert created_co.status_code == 201, created_co.text
    cid = int(created_co.json()["id"])

    async def _run() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            due_day = date(THIS_YEAR, 4, 15)
            now_dt = datetime(THIS_YEAR, 4, 14, 16, 0, tzinfo=OSLO)  # 24h window

            async with sessions() as db:
                usr = await db.get(User, user_id)
                comp = await db.get(Company, cid)
                assert usr and comp
                await notifications_service.register_device(
                    db,
                    usr,
                    installation_id="psd2-mix-dev-0001",
                    platform=PushPlatform.IOS,
                    expo_push_token="ExponentPushToken[psd2MixTok123456]",
                )
                db.add(
                    BankConsent(
                        company_id=cid,
                        provider="ztl",
                        external_consent_id="consent-mix",
                        status=BankConsentStatus.AKTIV.value,
                        last_synced_at=now_dt - timedelta(hours=1),
                    )
                )
                sup = await parties.create_party(
                    db,
                    company=comp,
                    party_type=PartyType.LEVERANDOR,
                    name="Mix Leverandør AS",
                )

                # Bill 1: SupplierInvoice with a recent issue_date (April 13), paid on April 14.
                await leverandor_service.register_supplier_invoice(
                    db,
                    company=comp,
                    party_id=sup.id,
                    invoice_number="MIX-1",
                    invoice_date=date(THIS_YEAR, 4, 13),
                    due_date=due_day,
                    description="Ny faktura",
                    payment_reference="999000111",
                    lines=[
                        leverandor_service.SupplierInvoiceLineInput(
                            type_code="kontorrekvisita",
                            gross_amount=Decimal("500.00"),
                            tax_code="1",
                        )
                    ],
                )
                # Bill 2: Unbooked EHF with issue_date=None, already paid at bank on March 25!
                db.add(
                    PeppolIncomingDocument(
                        company_id=cid,
                        transmission_id="tx-mix-ehf-1",
                        document_type=IncomingDocumentType.FAKTURA,
                        status=IncomingStatus.NY,
                        seller_name="Mix Leverandør AS",
                        seller_peppol_id="0192:910000004",
                        invoice_number="EHF-MIX-1",
                        issue_date=None,
                        due_date=due_day,
                        currency="NOK",
                        net_amount=Decimal("1000.00"),
                        vat_amount=Decimal("250.00"),
                        gross_amount=Decimal("1250.00"),
                        payment_reference="1234567890",
                        ehf_xml="<Invoice/>",
                        ehf_sha256="b" * 64,
                        received_at=now_dt - timedelta(days=25),
                    )
                )
                bank_acc = await db.scalar(
                    select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid)
                )
                assert bank_acc is not None
                stmt_file = BankStatementFile(
                    company_id=cid,
                    filename="psd2.xml",
                    content_type="application/xml",
                    byte_size=64,
                    sha256="a" * 64,
                    storage_key=f"bank/{cid}/psd2-mix.xml",
                    camt_version="001.08",
                )
                db.add(stmt_file)
                await db.flush()
                stmt = BankStatement(
                    company_id=cid,
                    file_id=stmt_file.id,
                    bank_account_id=bank_acc.id,
                    statement_ref="STMT-MIX-1",
                    from_date=date(THIS_YEAR, 3, 1),
                    to_date=date(THIS_YEAR, 4, 14),
                    opening_balance=Decimal("50000.00"),
                    closing_balance=Decimal("48250.00"),
                )
                db.add(stmt)
                await db.flush()
                # Payment for Bill 1 on April 14 and payment for Bill 2 on March 25.
                db.add(
                    BankStatementLine(
                        statement_id=stmt.id,
                        company_id=cid,
                        bank_account_id=bank_acc.id,
                        dedup_key="mix-line-1",
                        booking_date=date(THIS_YEAR, 4, 14),
                        amount=Decimal("500.00"),
                        currency="NOK",
                        direction=CashFlowDirection.UT,
                        remittance="Betaling MIX-1",
                        kid="999000111",
                    )
                )
                db.add(
                    BankStatementLine(
                        statement_id=stmt.id,
                        company_id=cid,
                        bank_account_id=bank_acc.id,
                        dedup_key="mix-line-2",
                        booking_date=date(THIS_YEAR, 3, 25),
                        amount=Decimal("1250.00"),
                        currency="NOK",
                        direction=CashFlowDirection.UT,
                        remittance="Betaling EHF-MIX-1",
                        kid="1234567890",
                    )
                )
                await db.commit()

            sent: list[PushPayload] = []

            async def capture_sender(
                _device: PushDevice, payload: PushPayload, _settings: Settings
            ) -> DeliveryOutcome:
                sent.append(payload)
                return DeliveryOutcome(sent=True, provider="test")

            transport.set_sender_override(capture_sender)
            try:
                async with sessions() as db:
                    summary = await psd2_planned_payments.sweep_unplanned_bills(db, now=now_dt)
                    assert summary.supplier_due_notifications_sent == 0
                    assert sent == []
            finally:
                transport.set_sender_override(None)
        finally:
            await engine.dispose()

    asyncio.run(_run())
