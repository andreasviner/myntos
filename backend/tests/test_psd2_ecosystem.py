"""Ecosystem integration tests for PSD2 (ZTL Payment V2) across Myntos.

Covers Workstream 6:
1. Multi-client accounting bureau overview (``GET /api/v1/klienter``):
   - Batched per-company PSD2 fields (``psd2_connected_accounts``,
     ``psd2_consent_status`` priority ``utlopt`` > ``utlop_snart`` > ``aktiv`` >
     ``venter`` > ``None``, earliest active ``psd2_consent_expires_at``, latest
     ``psd2_last_synced_at``, ``psd2_pending_payments_count``).
   - Strict company & user isolation (another user's company PSD2 rows never leak).
2. Outbound company webhooks (``domain/webhooks/service.py`` + ``ztl_service.py`` +
   ``ztl_sync.py``):
   - Public catalogue ``GET /api/v1/webhooks/events`` lists all 12 events including
     ``bank.transaksjoner_synkronisert``, ``bank.betaling_oppdatert``, and
     ``bank.samtykke_utloper`` with exact ``resource_type`` and ``fetch_path``.
   - ``bank.transaksjoner_synkronisert`` emitted when ``lines_new > 0`` (and skipped
     when ``lines_new == 0``) with signed HMAC-SHA256 and non-sensitive ``data``.
   - ``bank.betaling_oppdatert`` emitted on both inbound ZTL webhook status change
     and live status refresh (and skipped when status is unchanged).
   - ``bank.samtykke_utloper`` emitted during ``ztl_sync.sync_once`` on transitions
     into ``utlop_snart`` and ``utlopt``.
   - Best-effort guarantee: outbound webhook failure never breaks primary bank sync
     or payment status updates.
3. Zero-PII operator ``GET /api/v1/drift/statistikk`` ``open_banking`` block:
   - Exact aggregate counts across onboardings, consents, connected accounts,
     30-day payments, pending payments, and 24-hour inbound ZTL webhooks.
   - Strict zero-PII assertion: zero orgnrs, company names, BBAN/IBANs, creditor
     names, or monetary amounts appear anywhere in the JSON response.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.api.v1.webhooks import get_webhook_transport
from myntos.auth.operator import new_key
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentInstruction,
    BankWebhookEvent,
)
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks.models import WebhookDelivery
from myntos.integrations import ztl, ztl_sync
from tests.conftest import register, write
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_NO,
    ORGNR_A,
    ORGNR_B,
    FakeZtlServer,
    _setup_ready_account,
)

ORGNR_C = "910000020"
ORGNR_D = "910000039"
ACCOUNT_A = "15062033158"
ACCOUNT_B = "98765432103"


def _create_company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str,
    name: str,
    bank_account: str = ACCOUNT_A,
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": utc_now().year,
            "bank_account": bank_account,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _sessions_for(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(FastAPI, client.app)
    return cast(
        async_sessionmaker[AsyncSession],
        app.dependency_overrides[get_import_sessions](),
    )


def _run_db(client: TestClient, fn: Callable[[AsyncSession], Awaitable[None]]) -> None:
    sessions_factory = _sessions_for(client)

    async def _go() -> None:
        async with sessions_factory() as db:
            await fn(db)
            await db.commit()

    portal = client.portal
    assert portal is not None
    portal.call(_go)


def _sign_ztl_webhook(body: bytes, *, secret: str, timestamp: int | None = None) -> tuple[str, str]:
    ts = str(int(time.time()) if timestamp is None else timestamp)
    digest = hmac.new(
        secret.encode("utf-8"),
        f"{ts}.".encode("ascii") + body,
        hashlib.sha256,
    ).hexdigest()
    return ts, f"v1={digest}"


@pytest.fixture
def fake_ztl(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeZtlServer]:
    """Configure sandbox ZTL credentials backed by :class:`FakeZtlServer`."""
    monkeypatch.setenv("ZTL_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("ZTL_TEST_PARTNER_ID", "partner-test-id")
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "client-test-id")
    monkeypatch.setenv("ZTL_TEST_SECRET", "super-secret-value-never-logged")
    monkeypatch.setenv("ZTL_TEST_SECRET_KEY_ID", "key-test-id")
    monkeypatch.delenv("ZTL_REQUIRE_PAID_PLAN", raising=False)
    get_settings.cache_clear()
    ztl.ZTL_CLIENT.clear_caches()

    server = FakeZtlServer()
    oidc_transport = httpx.MockTransport(server.handle_oidc)
    api_transport = httpx.MockTransport(server.handle_api)
    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_oidc_client",
        lambda base_url: httpx.AsyncClient(base_url=base_url, transport=oidc_transport),
    )
    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_api_client",
        lambda base_url: httpx.AsyncClient(base_url=base_url, transport=api_transport),
    )

    yield server

    ztl.ZTL_CLIENT.clear_caches()
    get_settings.cache_clear()


@pytest.fixture
def webhook_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


# --- 1. Multi-client /klienter/ PSD2 indicators & isolation -------------------------


def test_klienter_psd2_fields_and_company_isolation(client: TestClient) -> None:
    """/api/v1/klienter computes batched PSD2 status per company with strict isolation."""
    session_a = register(client, "byraa-psd2@example.no", full_name="Byraa Eier")
    org_a: int = session_a["memberships"][0]["organization_id"]

    co_active = _create_company(client, org_a, orgnr=ORGNR_A, name="Aktiv Bank AS")
    co_expired = _create_company(client, org_a, orgnr=ORGNR_B, name="Utlopt Bank AS")
    co_plain = _create_company(client, org_a, orgnr=ORGNR_C, name="Uten PSD2 AS")

    # Separate user with their own company that must never leak into User A's overview.
    other = TestClient(client.app, base_url=str(client.base_url))
    with other:
        session_b = register(other, "annen-psd2@example.no", full_name="Annen Bruker")
        org_b: int = session_b["memberships"][0]["organization_id"]
        co_other = _create_company(other, org_b, orgnr=ORGNR_D, name="Annen Eier AS")

    now = utc_now()
    soon_expiry = now + timedelta(days=8)
    far_expiry = now + timedelta(days=120)
    past_expiry = now - timedelta(days=2)
    older_sync = now - timedelta(hours=12)
    latest_sync = now - timedelta(hours=1)

    async def seed(db: AsyncSession) -> None:
        # Company 1: 1 expiring-soon consent + 1 active consent, 2 connected accounts,
        # 1 Unsigned + 1 PartlySigned + 1 Completed payment -> 2 pending.
        c_soon = BankConsent(
            company_id=co_active["id"],
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=soon_expiry,
        )
        c_far = BankConsent(
            company_id=co_active["id"],
            provider="ztl",
            bic="SPRBNOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=far_expiry,
        )
        db.add_all([c_soon, c_far])
        await db.flush()
        db.add_all(
            [
                BankConnectedAccount(
                    company_id=co_active["id"],
                    consent_id=c_soon.id,
                    external_account_id="ext-active-1",
                    bic="DNBANOKK",
                    bban=ACCOUNT_A,
                    currency="NOK",
                    last_synced_at=older_sync,
                ),
                BankConnectedAccount(
                    company_id=co_active["id"],
                    consent_id=c_far.id,
                    external_account_id="ext-active-2",
                    bic="SPRBNOKK",
                    bban=ACCOUNT_B,
                    currency="NOK",
                    last_synced_at=latest_sync,
                ),
                BankPaymentInstruction(
                    company_id=co_active["id"],
                    kind="domestic",
                    external_payment_id="pay-u1",
                    end_to_end_id="e2e-u1",
                    source_account=ACCOUNT_A,
                    creditor_name="Lev A",
                    creditor_account=CREDITOR_NO,
                    amount=Decimal("100.00"),
                    currency="NOK",
                    due_date=date.today() + timedelta(days=1),
                    status="Unsigned",
                ),
                BankPaymentInstruction(
                    company_id=co_active["id"],
                    kind="domestic",
                    external_payment_id="pay-ps1",
                    end_to_end_id="e2e-ps1",
                    source_account=ACCOUNT_A,
                    creditor_name="Lev B",
                    creditor_account=CREDITOR_NO,
                    amount=Decimal("200.00"),
                    currency="NOK",
                    due_date=date.today() + timedelta(days=1),
                    status="PartlySigned",
                ),
                BankPaymentInstruction(
                    company_id=co_active["id"],
                    kind="domestic",
                    external_payment_id="pay-done",
                    end_to_end_id="e2e-done",
                    source_account=ACCOUNT_A,
                    creditor_name="Lev C",
                    creditor_account=CREDITOR_NO,
                    amount=Decimal("300.00"),
                    currency="NOK",
                    due_date=date.today() + timedelta(days=1),
                    status="Completed",
                ),
            ]
        )

        # Company 2: expired consent outranks expiring-soon; revoked ignored.
        # Only account attached to active/expiring consent counts as active connected account.
        c_exp = BankConsent(
            company_id=co_expired["id"],
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=past_expiry,
        )
        c_exp_soon = BankConsent(
            company_id=co_expired["id"],
            provider="ztl",
            bic="SPRBNOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=soon_expiry,
        )
        c_revoked = BankConsent(
            company_id=co_expired["id"],
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.TILBAKEKALT.value,
            expires_at=far_expiry,
        )
        db.add_all([c_exp, c_exp_soon, c_revoked])
        await db.flush()
        db.add_all(
            [
                BankConnectedAccount(
                    company_id=co_expired["id"],
                    consent_id=c_exp.id,
                    external_account_id="ext-exp-old",
                    bic="DNBANOKK",
                    bban=ACCOUNT_A,
                    currency="NOK",
                ),
                BankConnectedAccount(
                    company_id=co_expired["id"],
                    consent_id=c_exp_soon.id,
                    external_account_id="ext-exp-live",
                    bic="SPRBNOKK",
                    bban=ACCOUNT_B,
                    currency="NOK",
                ),
            ]
        )

        # Other user's company: expired consent + connected account + pending payment.
        c_other = BankConsent(
            company_id=co_other["id"],
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.UTLOPT.value,
            expires_at=past_expiry,
        )
        db.add(c_other)
        await db.flush()
        db.add(
            BankPaymentInstruction(
                company_id=co_other["id"],
                kind="domestic",
                external_payment_id="pay-other",
                end_to_end_id="e2e-other",
                source_account=ACCOUNT_A,
                creditor_name="Hemmelig Lev",
                creditor_account=CREDITOR_NO,
                amount=Decimal("999.00"),
                currency="NOK",
                due_date=date.today() + timedelta(days=1),
                status="Unsigned",
            )
        )

    _run_db(client, seed)

    resp = client.get("/api/v1/klienter")
    assert resp.status_code == 200, resp.text
    rows = {row["company_id"]: row for row in resp.json()["clients"]}
    assert set(rows.keys()) == {co_active["id"], co_expired["id"], co_plain["id"]}
    assert co_other["id"] not in rows
    assert "Annen Eier AS" not in resp.text

    r_active = rows[co_active["id"]]
    assert r_active["psd2_connected_accounts"] == 2
    assert r_active["psd2_consent_status"] == "utlop_snart"
    assert r_active["psd2_consent_expires_at"] is not None
    assert (
        abs(
            datetime.fromisoformat(r_active["psd2_consent_expires_at"]) - soon_expiry
        ).total_seconds()
        < 2
    )
    assert r_active["psd2_last_synced_at"] is not None
    assert (
        abs(datetime.fromisoformat(r_active["psd2_last_synced_at"]) - latest_sync).total_seconds()
        < 2
    )
    assert r_active["psd2_pending_payments_count"] == 2

    r_expired = rows[co_expired["id"]]
    assert r_expired["psd2_connected_accounts"] == 1
    assert r_expired["psd2_consent_status"] == "utlopt"
    assert r_expired["psd2_pending_payments_count"] == 0

    r_plain = rows[co_plain["id"]]
    assert r_plain["psd2_connected_accounts"] == 0
    assert r_plain["psd2_consent_status"] is None
    assert r_plain["psd2_consent_expires_at"] is None
    assert r_plain["psd2_last_synced_at"] is None
    assert r_plain["psd2_pending_payments_count"] == 0


# --- 2. Outbound company webhooks for PSD2 events -----------------------------------


def test_outbound_webhook_catalog_includes_psd2_events(client: TestClient) -> None:
    """GET /api/v1/webhooks/events exposes the 3 new PSD2 events with exact metadata."""
    resp = client.get("/api/v1/webhooks/events")
    assert resp.status_code == 200, resp.text
    events = {item["event_type"]: item for item in resp.json()["events"]}
    assert len(events) == 12

    assert events["bank.transaksjoner_synkronisert"]["resource_type"] == "bank_connected_account"
    assert (
        events["bank.transaksjoner_synkronisert"]["fetch_path"]
        == "/api/v1/companies/{company_id}/betalinger/bankkobling/kontoer"
    )
    assert events["bank.betaling_oppdatert"]["resource_type"] == "bank_payment_instruction"
    assert (
        events["bank.betaling_oppdatert"]["fetch_path"]
        == "/api/v1/companies/{company_id}/betalinger/bankkobling/betalinger/{resource_id}"
    )
    assert events["bank.samtykke_utloper"]["resource_type"] == "bank_consent"
    assert (
        events["bank.samtykke_utloper"]["fetch_path"]
        == "/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke/{resource_id}"
    )


def test_outbound_webhooks_dispatched_on_sync_payment_and_consent_expiry(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    webhook_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All 3 PSD2 events dispatch signed payloads with non-PII data and survive errors."""
    del webhook_key
    session = register(client, "psd2-wh@example.no", full_name="Webhook PSD2 Eier")
    org_id: int = session["memberships"][0]["organization_id"]
    company = _create_company(client, org_id, orgnr=ORGNR_A, name="PSD2 Hook AS")
    cid: int = company["id"]

    # Register a company outbound webhook endpoint subscribed to all 3 bank.* events.
    ep_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "ERP Bank Hook",
            "url": "https://hooks.example.com/psd2",
            "events": [
                "bank.transaksjoner_synkronisert",
                "bank.betaling_oppdatert",
                "bank.samtykke_utloper",
            ],
        },
    )
    assert ep_resp.status_code == 201, ep_resp.text
    signing_secret: str = ep_resp.json()["signing_secret"]

    # Capture all outbound webhook HTTP requests offline.
    captured: list[httpx.Request] = []

    def capture_handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    mock_transport = httpx.MockTransport(capture_handler)
    app = cast(FastAPI, client.app)
    app.dependency_overrides[get_webhook_transport] = lambda: mock_transport

    # Onboard, grant consent, and discover the connected bank account (FakeZtlServer default
    # account already matches ACCOUNT_A = 15062033158).
    fake_ztl.entries = [
        {
            "transactionId": "BK-HOOK-1",
            "postedAmount": {"amount": "1500.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{date.today().isoformat()}T08:00:00Z",
            "valueDateTime": f"{date.today().isoformat()}T08:00:00Z",
            "remittanceInformation": {"unstructured": "Innbetaling 1"},
            "debtor": {"name": "Kunde 1"},
        }
    ]
    consent_id, connected_account_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # 2a. Transaction sync with new lines -> dispatches bank.transaksjoner_synkronisert.
    sync_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_resp.status_code == 200, sync_resp.text
    assert sync_resp.json()["lines_new"] > 0

    sync_reqs = [
        r for r in captured if r.headers["X-Myntos-Event"] == "bank.transaksjoner_synkronisert"
    ]
    assert len(sync_reqs) == 1
    req_sync = sync_reqs[0]
    assert webhook_service.verify_signature(
        signing_secret,
        int(req_sync.headers["X-Myntos-Timestamp"]),
        req_sync.content,
        req_sync.headers["X-Myntos-Signature"],
    )
    payload_sync = json.loads(req_sync.content.decode("utf-8"))
    assert payload_sync["event_type"] == "bank.transaksjoner_synkronisert"
    assert payload_sync["resource_type"] == "bank_connected_account"
    assert payload_sync["resource_id"] == str(connected_account_id)
    assert payload_sync["company_id"] == cid
    assert payload_sync["data"]["connected_account_id"] == connected_account_id
    assert payload_sync["data"]["lines_new"] == sync_resp.json()["lines_new"]
    assert payload_sync["data"]["lines_known"] == 0
    assert "from_date" in payload_sync["data"]
    assert "to_date" in payload_sync["data"]
    assert "PSD2 Hook AS" not in req_sync.content.decode("utf-8")

    # Re-syncing identical entries yields lines_new == 0 -> no duplicate webhook emitted.
    captured.clear()
    resync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert resync.status_code == 200
    assert resync.json()["lines_new"] == 0
    assert captured == []

    # 2b. Create a payment instruction, then advance its status via inbound ZTL webhook
    # and via live poll refresh -> bank.betaling_oppdatert dispatched on each transition.
    tomorrow = (date.today() + timedelta(days=2)).isoformat()
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": connected_account_id,
            "items": [
                {
                    "creditor_name": "Leverandor Hook AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "550.00",
                    "due_date": tomorrow,
                    "message": "Faktura 55",
                }
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert pay.status_code == 201, pay.text
    instr = pay.json()["instructions"][0]
    instruction_id: int = instr["id"]
    ext_pid: str = instr["external_payment_id"]

    # Configure inbound ZTL webhook secret and post PAYMENT_STATUS -> InProgress.
    ztl_wh_secret = "ztl_whsec_ecosystem_test_secret"
    ztl_wh_bearer = "ztl-ecosystem-bearer"
    monkeypatch.setenv("ZTL_WEBHOOK_SIGNING_SECRET", ztl_wh_secret)
    monkeypatch.setenv("ZTL_WEBHOOK_BEARER_TOKEN", ztl_wh_bearer)
    get_settings.cache_clear()

    captured.clear()
    inbound_body = json.dumps(
        {
            "id": "ztl-evt-pay-1",
            "type": "PAYMENT_STATUS",
            "occurredAt": utc_now().isoformat(),
            "data": {
                "paymentId": ext_pid,
                "status": "InProgress",
                "statusReason": "Sent to bank",
            },
        }
    ).encode("utf-8")
    ts_in, sig_in = _sign_ztl_webhook(inbound_body, secret=ztl_wh_secret)
    wh_in = client.post(
        "/api/v1/webhooks/ztl",
        content=inbound_body,
        headers={
            "X-ZTL-Webhook-Timestamp": ts_in,
            "X-ZTL-Webhook-Signature": sig_in,
            "Authorization": f"Bearer {ztl_wh_bearer}",
            "X-ZTL-Webhook-Event": "PAYMENT_STATUS",
        },
    )
    assert wh_in.status_code == 200, wh_in.text
    assert len(captured) == 1
    pay_payload = json.loads(captured[0].content.decode("utf-8"))
    assert pay_payload["event_type"] == "bank.betaling_oppdatert"
    assert pay_payload["resource_type"] == "bank_payment_instruction"
    assert pay_payload["resource_id"] == str(instruction_id)
    assert pay_payload["data"] == {
        "instruction_id": instruction_id,
        "kind": "domestic",
        "status": "InProgress",
        "previous_status": "Unsigned",
        "status_reason": "Sent to bank",
    }
    assert "Leverandor Hook AS" not in captured[0].content.decode("utf-8")

    # Poll refresh when status is unchanged -> no webhook emitted.
    captured.clear()
    fake_ztl.payment_statuses[ext_pid]["status"] = "InProgress"
    poll_same = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instruction_id}/oppdater",
        headers={"User-Agent": BROWSER_UA},
    )
    assert poll_same.status_code == 200
    assert captured == []

    # Poll refresh when bank advances status to Completed -> bank.betaling_oppdatert emitted!
    fake_ztl.payment_statuses[ext_pid]["status"] = "Completed"
    poll_done = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instruction_id}/oppdater",
        headers={"User-Agent": BROWSER_UA},
    )
    assert poll_done.status_code == 200
    assert len(captured) == 1
    done_payload = json.loads(captured[0].content.decode("utf-8"))
    assert done_payload["event_type"] == "bank.betaling_oppdatert"
    assert done_payload["data"]["previous_status"] == "InProgress"
    assert done_payload["data"]["status"] == "Completed"

    # 2c. Consent expiry sweep via ztl_sync.sync_once -> bank.samtykke_utloper emitted
    # when transitioning aktiv -> utlop_snart and utlop_snart -> utlopt.
    now = utc_now()
    soon = now + timedelta(days=5)

    async def set_consent_expiring(db: AsyncSession) -> None:
        consent = await db.get(BankConsent, consent_id)
        assert consent is not None
        consent.status = BankConsentStatus.AKTIV.value
        consent.expires_at = soon

    _run_db(client, set_consent_expiring)

    captured.clear()
    sessions_factory = _sessions_for(client)
    storage = app.dependency_overrides[get_document_storage]()

    async def run_sweep_soon() -> None:
        report = await ztl_sync.sync_once(
            sessions_factory,
            storage,
            sync_ais=False,
            now=now,
            deliver_webhooks=True,
            webhook_transport=mock_transport,
        )
        assert report.consents_updated == 1
        assert report.consents_expiring_soon == 1

    assert client.portal is not None
    client.portal.call(run_sweep_soon)

    exp_reqs = [r for r in captured if r.headers["X-Myntos-Event"] == "bank.samtykke_utloper"]
    assert len(exp_reqs) == 1
    exp_payload = json.loads(exp_reqs[0].content.decode("utf-8"))
    assert exp_payload["resource_type"] == "bank_consent"
    assert exp_payload["resource_id"] == str(consent_id)
    assert exp_payload["data"]["consent_id"] == consent_id
    assert exp_payload["data"]["status"] == "utlop_snart"
    assert exp_payload["data"]["expires_at"] is not None

    # Advance clock past expiry -> transitions utlop_snart -> utlopt and emits again.
    captured.clear()

    async def run_sweep_expired() -> None:
        report = await ztl_sync.sync_once(
            sessions_factory,
            storage,
            sync_ais=False,
            now=soon + timedelta(hours=2),
            deliver_webhooks=True,
            webhook_transport=mock_transport,
        )
        assert report.consents_updated == 1

    client.portal.call(run_sweep_expired)
    exp2_reqs = [r for r in captured if r.headers["X-Myntos-Event"] == "bank.samtykke_utloper"]
    assert len(exp2_reqs) == 1
    exp2_payload = json.loads(exp2_reqs[0].content.decode("utf-8"))
    assert exp2_payload["data"]["status"] == "utlopt"

    # 2d. Best-effort guarantee: if webhook enqueueing raises, primary sync still commits.
    fake_ztl.entries.append(
        {
            "transactionId": "tx-best-effort-1",
            "postedAmount": {"amount": "420.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{date.today().isoformat()}T09:00:00Z",
            "valueDateTime": f"{date.today().isoformat()}T09:00:00Z",
            "remittanceInformation": {"unstructured": "Best effort sync test"},
            "debtor": {"name": "Kunde Best Effort"},
        }
    )

    async def boom_dispatch(*args: Any, **kwargs: Any) -> list[WebhookDelivery]:
        del args, kwargs
        raise RuntimeError("Simulated webhook DB hiccup")

    monkeypatch.setattr(webhook_service, "dispatch_event", boom_dispatch)

    # Restore consent to active so sync succeeds despite broken webhook dispatch.
    async def restore_consent(db: AsyncSession) -> None:
        consent = await db.get(BankConsent, consent_id)
        assert consent is not None
        consent.status = BankConsentStatus.AKTIV.value
        consent.expires_at = utc_now() + timedelta(days=90)

    _run_db(client, restore_consent)

    resilient = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert resilient.status_code == 200, resilient.text
    assert resilient.json()["lines_new"] == 1


# --- 3. Zero-PII Operator /drift/statistikk open_banking block ----------------------


def test_operator_drift_stats_open_banking_zero_pii(
    client: TestClient,
    operator_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/api/v1/drift/statistikk returns exact open_banking counts with zero PII leakage."""
    monkeypatch.setenv("ZTL_ENVIRONMENT", "production")
    monkeypatch.setenv("ZTL_PARTNER_ID", "partner-prod")
    monkeypatch.setenv("ZTL_CLIENT_ID", "client-prod")
    monkeypatch.setenv("ZTL_SECRET", "prod-secret-do-not-leak")
    monkeypatch.setenv("ZTL_SECRET_KEY_ID", "prod-key-id")
    monkeypatch.setenv("ZTL_WEBHOOK_SIGNING_SECRET", "wh-secret-do-not-leak")
    get_settings.cache_clear()

    session = register(client, "drift-psd2@example.no", full_name="Drift PSD2 Eier")
    org_id: int = session["memberships"][0]["organization_id"]
    co_open = _create_company(client, org_id, orgnr=ORGNR_A, name="Hemmelig Drift AS")
    co_prog = _create_company(client, org_id, orgnr=ORGNR_B, name="Startet Onboarding AS")
    co_closed = _create_company(client, org_id, orgnr=ORGNR_C, name="Stengt Selskap AS")

    now = utc_now()

    async def seed(db: AsyncSession) -> None:
        from myntos.domain.ledger.models import Company

        closed_row = await db.scalar(select(Company).where(Company.id == co_closed["id"]))
        assert closed_row is not None
        closed_row.closed_at = now - timedelta(days=1)

        # Onboardings: 1 accepted (open), 1 in-progress (open),
        # plus 1 accepted on closed company (excluded).
        db.add_all(
            [
                BankOnboarding(
                    company_id=co_open["id"],
                    provider="ztl",
                    organization_number=ORGNR_A,
                    external_onboarding_id="ob-acc",
                    status="Accepted",
                ),
                BankOnboarding(
                    company_id=co_prog["id"],
                    provider="ztl",
                    organization_number=ORGNR_B,
                    external_onboarding_id="ob-prog",
                    status="Pending",
                ),
                BankOnboarding(
                    company_id=co_closed["id"],
                    provider="ztl",
                    organization_number=ORGNR_C,
                    external_onboarding_id="ob-closed",
                    status="Accepted",
                ),
            ]
        )

        # Consents on open companies: 1 active (>14d), 1 active expiring soon (<=14d),
        # 1 expired, 1 revoked. Closed company's active consent is excluded.
        c_ok = BankConsent(
            company_id=co_open["id"],
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=now + timedelta(days=90),
        )
        c_expiring = BankConsent(
            company_id=co_open["id"],
            provider="ztl",
            bic="SPRBNOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=now + timedelta(days=7),
        )
        c_expired = BankConsent(
            company_id=co_prog["id"],
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=now - timedelta(days=1),
        )
        c_closed = BankConsent(
            company_id=co_closed["id"],
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.AKTIV.value,
            expires_at=now + timedelta(days=90),
        )
        db.add_all([c_ok, c_expiring, c_expired, c_closed])
        await db.flush()

        # Connected accounts: 2 under active/expiring open consents,
        # 1 under expired, and 1 under closed.
        db.add_all(
            [
                BankConnectedAccount(
                    company_id=co_open["id"],
                    consent_id=c_ok.id,
                    external_account_id="acct-1",
                    bic="DNBANOKK",
                    bban="15062033158",
                    iban="NO9315062033158",
                    currency="NOK",
                ),
                BankConnectedAccount(
                    company_id=co_open["id"],
                    consent_id=c_expiring.id,
                    external_account_id="acct-2",
                    bic="SPRBNOKK",
                    bban="98765432103",
                    currency="NOK",
                ),
                BankConnectedAccount(
                    company_id=co_prog["id"],
                    consent_id=c_expired.id,
                    external_account_id="acct-expired",
                    bic="DNBANOKK",
                    bban="86011117947",
                    currency="NOK",
                ),
                BankConnectedAccount(
                    company_id=co_closed["id"],
                    consent_id=c_closed.id,
                    external_account_id="acct-closed",
                    bic="DNBANOKK",
                    bban="12345678903",
                    currency="NOK",
                ),
            ]
        )

        # Payments:
        # - 1 Completed (2d ago) -> counted in 30d total & completed
        # - 1 Rejected (5d ago) -> counted in 30d total & failed
        # - 1 Unsigned (1d ago) -> counted in 30d total & pending_now
        # - 1 PartlySigned (3d ago) -> counted in 30d total & pending_now
        # - 1 InProgress (45d ago) -> NOT in 30d total, YES in pending_now
        # - 1 Completed (60d ago) -> NOT in 30d total
        # - 1 Unsigned on closed company -> excluded from pending_now
        pay_rows = [
            (
                "p-done-recent",
                "Completed",
                Decimal("12345.67"),
                now - timedelta(days=2),
                co_open["id"],
            ),
            (
                "p-fail-recent",
                "Rejected",
                Decimal("777.00"),
                now - timedelta(days=5),
                co_open["id"],
            ),
            ("p-unsigned", "Unsigned", Decimal("888.00"), now - timedelta(days=1), co_open["id"]),
            ("p-partly", "PartlySigned", Decimal("999.00"), now - timedelta(days=3), co_open["id"]),
            (
                "p-inprog-old",
                "InProgress",
                Decimal("444.00"),
                now - timedelta(days=45),
                co_open["id"],
            ),
            ("p-done-old", "Completed", Decimal("555.00"), now - timedelta(days=60), co_open["id"]),
            (
                "p-closed-pend",
                "Unsigned",
                Decimal("666.00"),
                now - timedelta(days=1),
                co_closed["id"],
            ),
        ]
        for pid, status, amount, created_at, company_id in pay_rows:
            db.add(
                BankPaymentInstruction(
                    company_id=company_id,
                    kind="domestic",
                    external_payment_id=pid,
                    end_to_end_id=f"e2e-{pid}",
                    source_account=ACCOUNT_A,
                    creditor_name="Hemmelig Mottaker AS",
                    creditor_account=CREDITOR_NO,
                    amount=amount,
                    currency="NOK",
                    due_date=date.today() + timedelta(days=1),
                    status=status,
                    created_at=created_at,
                )
            )

        # Inbound ZTL webhook events: 2 within 24h, 1 older than 24h.
        db.add_all(
            [
                BankWebhookEvent(
                    provider="ztl",
                    event_id="wh-recent-1",
                    event_type="PAYMENT_STATUS",
                    received_at=now - timedelta(hours=2),
                    processed=True,
                ),
                BankWebhookEvent(
                    provider="ztl",
                    event_id="wh-recent-2",
                    event_type="ONBOARDING_STATUS",
                    received_at=now - timedelta(hours=10),
                    processed=True,
                ),
                BankWebhookEvent(
                    provider="ztl",
                    event_id="wh-old-1",
                    event_type="PAYMENT_STATUS",
                    received_at=now - timedelta(hours=36),
                    processed=True,
                ),
            ]
        )

    _run_db(client, seed)

    resp = client.get(
        "/api/v1/drift/statistikk",
        headers={"Authorization": f"Bearer {operator_key}"},
    )
    assert resp.status_code == 200, resp.text
    ob = resp.json()["open_banking"]
    assert ob == {
        "environment": "production",
        "configured": True,
        "webhook_configured": True,
        "onboarded_companies_accepted": 1,
        "onboardings_in_progress": 1,
        "active_consents": 2,
        "expiring_consents": 1,
        "connected_accounts": 2,
        "payments_last_30d_total": 5,
        "payments_last_30d_completed": 1,
        "payments_last_30d_failed": 1,
        "payments_pending_now": 3,
        "inbound_webhooks_last_24h": 2,
    }

    # Strictly zero-PII: no company names, orgnrs, accounts, creditors, amounts, or secrets.
    raw = resp.text
    for forbidden in (
        "Hemmelig Drift AS",
        "Startet Onboarding AS",
        "Stengt Selskap AS",
        "Hemmelig Mottaker AS",
        ORGNR_A,
        ORGNR_B,
        ORGNR_C,
        "15062033158",
        "NO9315062033158",
        "98765432103",
        CREDITOR_NO,
        "12345.67",
        "prod-secret-do-not-leak",
        "wh-secret-do-not-leak",
    ):
        assert forbidden not in raw, f"PII/secret leaked into /drift/statistikk: {forbidden}"
