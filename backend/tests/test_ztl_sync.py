"""Tests for ZTL webhook subscription API, background sweep engine, CLI, and bulk AIS routes.

Covers Workstream 1:
- All ZTL V2 webhook subscription & supported company-types client methods.
- ``ztl_sync.sync_once()`` polling non-final onboardings, payments (with PSU headers
  omitted), consents (``aktiv`` -> ``utlop_snart`` -> ``utlopt`` and recent ``venter``),
  and unattended AIS sync (respecting ``auto_sync_enabled`` and paid-plan gating).
- PSD2 RTS Art. 36(5) max-4-per-Oslo-day unattended AIS rate limit & daily reset.
- Operator CLI (``check``, ``status``, ``on``, ``off``, ``test``, ``deliveries``,
  ``retry``, ``rotate-secret``) against mocked HTTP transport.
- ``PATCH .../samtykke/{consent_id}/autosynk`` and ``POST .../synkroniser-alle``:
  per-account error isolation, ``kid_invoice_matches_count``, company isolation
  (404 cross-company), role permissions, and agent-key scopes / approval holds.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.bank.errors import InvalidOpenBankingRequestError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentInstruction,
)
from myntos.integrations import ztl, ztl_sync
from myntos.storage.base import DocumentStorage
from tests.conftest import agent_header, join_company, register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_faktura_api import create_draft, issue
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_NO,
    ORGNR_A,
    ORGNR_B,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
)

OSLO = ZoneInfo("Europe/Oslo")
ACCOUNT_SECOND = "98765432103"
ACCOUNT_UNLINKED = "86011117947"
CUSTOMER_ORGNR = "915933149"


@dataclass
class ExtendedFakeZtlServer(FakeZtlServer):
    """Extends :class:`FakeZtlServer` with webhooks, company types, and per-account mocks."""

    supported_company_types_no: list[dict[str, str]] = field(
        default_factory=lambda: [
            {"code": "AS", "description": "Aksjeselskap"},
            {"code": "ASA", "description": "Allmennaksjeselskap"},
            {"code": "ENK", "description": "Enkeltpersonforetak"},
        ]
    )
    subscriptions: dict[str, dict[str, Any]] = field(default_factory=dict)
    subscription_counter: int = 0
    deliveries: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    delivery_details: dict[str, dict[str, Any]] = field(default_factory=dict)
    retried_deliveries: list[tuple[str, str]] = field(default_factory=list)
    test_succeeds: bool = True
    fail_entries_for_account_ids: set[str] = field(default_factory=set)
    entries_error_by_account_id: dict[str, tuple[int, dict[str, Any]]] = field(default_factory=dict)
    entries_by_account_id: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    ais_entry_calls: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    def handle_api(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method.upper()
        body = self._json_body(request)
        headers_lower = {k.lower(): v for k, v in request.headers.items()}
        req_headers = {"ztl-request-id": f"ztl-ext-{len(self.recorded_requests) + 1}"}

        # Handle international-payments enablement status before FakeZtlServer's
        # generic /onboarding/*/status branch.
        if method == "GET" and path == "/onboarding/international-payments-enablement/status":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            return httpx.Response(
                200, json={"status": self.international_status}, headers=req_headers
            )

        # Supported company types
        if method == "GET" and path.startswith("/api/companies/supported/"):
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            return httpx.Response(200, json=self.supported_company_types_no, headers=req_headers)

        # Webhook subscriptions
        if method == "GET" and path == "/api/webhooks/subscription/list":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            return httpx.Response(200, json=list(self.subscriptions.values()), headers=req_headers)

        if method == "POST" and path == "/api/webhooks/subscription":
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            self.subscription_counter += 1
            sid = f"sub-{self.subscription_counter}"
            now_iso = datetime.now(UTC).isoformat()
            sub_obj = {
                "id": sid,
                "targetUrl": body["targetUrl"],
                "enabled": True,
                "eventTypes": list(body["eventTypes"]),
                "hasBearerToken": bool(body.get("bearerToken")),
                "createdAt": now_iso,
                "updatedAt": now_iso,
            }
            self.subscriptions[sid] = sub_obj
            self.deliveries.setdefault(sid, [])
            return httpx.Response(
                201,
                json={**sub_obj, "signingSecret": f"whsec_created_{sid}"},
                headers=req_headers,
            )

        if path.startswith("/api/webhooks/subscription/"):
            rest = path[len("/api/webhooks/subscription/") :]
            parts = rest.split("/")
            sid = parts[0]
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            if sid not in self.subscriptions:
                return httpx.Response(404, json={"message": "Not found"}, headers=req_headers)
            sub_obj = self.subscriptions[sid]

            if len(parts) == 1:
                if method == "GET":
                    return httpx.Response(200, json=sub_obj, headers=req_headers)
                if method == "PATCH":
                    sub_obj["targetUrl"] = body["targetUrl"]
                    sub_obj["eventTypes"] = list(body["eventTypes"])
                    sub_obj["updatedAt"] = datetime.now(UTC).isoformat()
                    return httpx.Response(200, json=sub_obj, headers=req_headers)
                if method == "DELETE":
                    del self.subscriptions[sid]
                    return httpx.Response(204, headers=req_headers)

            if len(parts) == 2 and parts[1] == "rotate-secret" and method == "POST":
                return httpx.Response(
                    200,
                    json={"id": sid, "signingSecret": f"whsec_rotated_{sid}"},
                    headers=req_headers,
                )

            if len(parts) == 2 and parts[1] == "rotate-bearer-token" and method == "POST":
                sub_obj["hasBearerToken"] = bool(body.get("bearerToken"))
                sub_obj["updatedAt"] = datetime.now(UTC).isoformat()
                return httpx.Response(200, json=sub_obj, headers=req_headers)

            if len(parts) == 2 and parts[1] == "test" and method == "POST":
                return httpx.Response(
                    200,
                    json={
                        "deliveryId": f"deliv-test-{sid}",
                        "succeeded": self.test_succeeds,
                        "error": None if self.test_succeeds else "HTTP 500 from target",
                    },
                    headers=req_headers,
                )

            if len(parts) == 2 and parts[1] == "deliveries" and method == "GET":
                cursor = request.url.params.get("cursor")
                status_filter = request.url.params.get("status")
                rows = list(self.deliveries.get(sid, []))
                if status_filter:
                    rows = [r for r in rows if r["status"] == status_filter]
                if cursor == "page2":
                    return httpx.Response(
                        200,
                        json={"deliveries": rows[1:], "nextCursor": None},
                        headers=req_headers,
                    )
                next_cur = (
                    "page2" if len(rows) > 1 and request.url.params.get("limit") == "1" else None
                )
                page_rows = rows[:1] if next_cur else rows
                return httpx.Response(
                    200,
                    json={"deliveries": page_rows, "nextCursor": next_cur},
                    headers=req_headers,
                )

            if len(parts) == 3 and parts[1] == "deliveries" and method == "GET":
                did = parts[2]
                detail = self.delivery_details.get(did)
                if detail is None:
                    return httpx.Response(404, json={"message": "Not found"}, headers=req_headers)
                return httpx.Response(200, json=detail, headers=req_headers)

            if (
                len(parts) == 4
                and parts[1] == "deliveries"
                and parts[3] == "retry"
                and method == "POST"
            ):
                did = parts[2]
                self.retried_deliveries.append((sid, did))
                return httpx.Response(202, json={"deliveryId": did}, headers=req_headers)

        # Per-account AIS entries override (for multi-account / error isolation / rate-limit tests)
        if (
            method == "GET"
            and path.startswith("/api/v2/accounts/")
            and path.endswith(("/entries/extended", "/entries"))
        ):
            acct_id = path.split("/")[4]
            self.recorded_headers.append(headers_lower)
            self.recorded_requests.append((method, path, body))
            self.ais_entry_calls.append((acct_id, headers_lower))
            if acct_id in self.entries_error_by_account_id:
                err_status, err_payload = self.entries_error_by_account_id[acct_id]
                return httpx.Response(err_status, json=err_payload, headers=req_headers)
            if acct_id in self.fail_entries_for_account_ids:
                return httpx.Response(
                    502, json={"message": "Bank upstream unavailable"}, headers=req_headers
                )
            rows = self.entries_by_account_id.get(acct_id, self.entries)
            return httpx.Response(200, json={"accountEntries": rows}, headers=req_headers)

        return super().handle_api(request)


@pytest.fixture
def ext_ztl(monkeypatch: pytest.MonkeyPatch) -> Iterator[ExtendedFakeZtlServer]:
    """Configure sandbox ZTL credentials backed by :class:`ExtendedFakeZtlServer`."""
    monkeypatch.setenv("ZTL_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("ZTL_TEST_PARTNER_ID", "partner-test-id")
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "client-test-id")
    monkeypatch.setenv("ZTL_TEST_SECRET", "super-secret-value-never-logged")
    monkeypatch.setenv("ZTL_TEST_SECRET_KEY_ID", "key-test-id")
    monkeypatch.delenv("ZTL_REQUIRE_PAID_PLAN", raising=False)
    monkeypatch.delenv("ZTL_AUTO_SYNC_MAX_PER_DAY", raising=False)
    monkeypatch.delenv("ZTL_AUTO_SYNC_TIMES_OSLO", raising=False)
    get_settings.cache_clear()
    ztl.ZTL_CLIENT.clear_caches()

    server = ExtendedFakeZtlServer()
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


def _sessions_and_storage(
    client: TestClient,
) -> tuple[async_sessionmaker[AsyncSession], DocumentStorage]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    storage: DocumentStorage = app.dependency_overrides[get_document_storage]()
    return sessions, storage


# --- 1. ZTL Webhook Subscription Client & CLI -----------------------------------


def test_ztl_webhook_subscription_client_methods(ext_ztl: ExtendedFakeZtlServer) -> None:
    async def _run() -> None:
        company_types = await ztl.ZTL_CLIENT.list_supported_company_types("NO")
        assert [c.code for c in company_types] == ["AS", "ASA", "ENK"]

        # Create subscription with bearer token; repr() must never expose signing_secret.
        created = await ztl.ZTL_CLIENT.create_webhook_subscription(
            target_url="https://api.myntos.no/api/v1/webhooks/ztl",
            event_types=["ONBOARDING_STATUS", "PAYMENT_STATUS"],
            bearer_token="bearer-secret-1",
        )
        assert created.subscription.subscription_id == "sub-1"
        assert created.subscription.has_bearer_token is True
        assert created.subscription.event_types == ("ONBOARDING_STATUS", "PAYMENT_STATUS")
        assert created.signing_secret == "whsec_created_sub-1"
        assert "whsec_created_sub-1" not in repr(created)

        # List & get
        subs = await ztl.ZTL_CLIENT.list_webhook_subscriptions()
        assert len(subs) == 1
        fetched = await ztl.ZTL_CLIENT.get_webhook_subscription("sub-1")
        assert fetched.target_url == "https://api.myntos.no/api/v1/webhooks/ztl"

        # Partial update (event_types only) fetches existing targetUrl cleanly
        updated = await ztl.ZTL_CLIENT.update_webhook_subscription(
            "sub-1",
            event_types=["ONBOARDING_STATUS", "PAYMENT_STATUS", "PAYROLL_STATUS"],
        )
        assert updated.target_url == "https://api.myntos.no/api/v1/webhooks/ztl"
        assert updated.event_types == ("ONBOARDING_STATUS", "PAYMENT_STATUS", "PAYROLL_STATUS")

        # Rotate secret & bearer token
        rotated = await ztl.ZTL_CLIENT.rotate_webhook_secret("sub-1")
        assert rotated.signing_secret == "whsec_rotated_sub-1"
        assert "whsec_rotated_sub-1" not in repr(rotated)

        rotated_bearer = await ztl.ZTL_CLIENT.rotate_webhook_bearer_token(
            "sub-1", bearer_token="bearer-secret-2"
        )
        assert rotated_bearer.has_bearer_token is True

        with pytest.raises(InvalidOpenBankingRequestError):
            await ztl.ZTL_CLIENT.rotate_webhook_bearer_token("sub-1", bearer_token="   ")

        # Deliveries, pagination, detail, retry & test
        ext_ztl.deliveries["sub-1"] = [
            {
                "id": "deliv-1",
                "eventType": "PAYMENT_STATUS_COMPLETED",
                "status": "DELIVERED",
                "createdAt": "2026-12-12T10:00:00Z",
                "attemptCount": 1,
                "deliveredAt": "2026-12-12T10:00:01Z",
                "lastResponseCode": 200,
                "lastError": None,
            },
            {
                "id": "deliv-2",
                "eventType": "ONBOARDING_STATUS_ACCEPTED",
                "status": "FAILED",
                "createdAt": "2026-12-12T09:00:00Z",
                "attemptCount": 3,
                "lastResponseCode": 503,
                "lastError": "Service Unavailable",
            },
        ]
        ext_ztl.delivery_details["deliv-2"] = {
            "delivery": ext_ztl.deliveries["sub-1"][1],
            "payload": {"id": "evt-2", "type": "ONBOARDING_STATUS_ACCEPTED"},
            "attempts": [
                {
                    "attemptNumber": 1,
                    "startedAt": "2026-12-12T09:00:00Z",
                    "completedAt": "2026-12-12T09:00:02Z",
                    "targetUrl": "https://api.myntos.no/api/v1/webhooks/ztl",
                    "responseCode": 503,
                    "error": "Service Unavailable",
                }
            ],
            "retries": [{"id": "ret-1", "requestedAt": "2026-12-12T09:30:00Z"}],
        }

        page1 = await ztl.ZTL_CLIENT.list_webhook_deliveries("sub-1", limit=1)
        assert len(page1.deliveries) == 1
        assert page1.next_cursor == "page2"
        page2 = await ztl.ZTL_CLIENT.list_webhook_deliveries("sub-1", cursor=page1.next_cursor)
        assert len(page2.deliveries) == 1
        assert page2.deliveries[0].delivery_id == "deliv-2"
        assert page2.deliveries[0].last_response_code == 503

        detail = await ztl.ZTL_CLIENT.get_webhook_delivery("sub-1", "deliv-2")
        assert detail.payload["type"] == "ONBOARDING_STATUS_ACCEPTED"
        assert len(detail.attempts) == 1
        assert len(detail.retries) == 1

        retried = await ztl.ZTL_CLIENT.retry_webhook_delivery("sub-1", "deliv-2")
        assert retried.delivery_id == "deliv-2"
        assert ("sub-1", "deliv-2") in ext_ztl.retried_deliveries

        tested = await ztl.ZTL_CLIENT.test_webhook_subscription("sub-1")
        assert tested.succeeded is True
        assert tested.delivery_id == "deliv-test-sub-1"

        ext_ztl.test_succeeds = False
        tested_fail = await ztl.ZTL_CLIENT.test_webhook_subscription("sub-1")
        assert tested_fail.succeeded is False
        assert tested_fail.error == "HTTP 500 from target"

        # Delete subscription
        await ztl.ZTL_CLIENT.delete_webhook_subscription("sub-1")
        assert await ztl.ZTL_CLIENT.list_webhook_subscriptions() == ()

    asyncio.run(_run())


def test_ztl_sync_cli_commands_offline(
    ext_ztl: ExtendedFakeZtlServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # check (read-only)
    assert ztl_sync.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "environment:                sandbox" in out
    assert "oauth2_token:               OK" in out
    assert "supported_banks:            NO=2, SE=2, DK=2" in out
    assert "supported_company_types_no: 3 (AS, ASA, ENK)" in out
    assert "super-secret-value-never-logged" not in out

    # on (create with --secret-out mode 0600 and --bearer-env)
    monkeypatch.setenv("MY_ZTL_BEARER", "cli-bearer-secret")
    secret_file = tmp_path / "ztl-webhook.env"
    assert (
        ztl_sync.main(
            [
                "on",
                "--url",
                "https://api.myntos.no/api/v1/webhooks/ztl",
                "--bearer-env",
                "MY_ZTL_BEARER",
                "--secret-out",
                str(secret_file),
            ]
        )
        == 0
    )
    on_out = capsys.readouterr().out
    assert "Created ZTL webhook subscription sub-1" in on_out
    assert "whsec_created_sub-1" not in on_out
    assert (
        secret_file.read_text(encoding="utf-8")
        == "ZTL_WEBHOOK_SIGNING_SECRET=whsec_created_sub-1\n"
    )
    assert (secret_file.stat().st_mode & 0o777) == 0o600

    # on again updates existing subscription cleanly
    assert ztl_sync.main(["on", "--url", "https://api.myntos.no/api/v1/webhooks/ztl"]) == 0
    assert "Updated ZTL webhook subscription sub-1" in capsys.readouterr().out

    # status, test, deliveries, retry, rotate-secret, off
    ext_ztl.deliveries["sub-1"] = [
        {
            "id": "deliv-cli-1",
            "eventType": "PAYMENT_STATUS_COMPLETED",
            "status": "FAILED",
            "createdAt": "2026-12-12T10:00:00Z",
            "attemptCount": 2,
            "lastResponseCode": 502,
            "lastError": "Bad Gateway",
        }
    ]
    assert ztl_sync.main(["status"]) == 0
    assert "FAILED=1" in capsys.readouterr().out

    assert ztl_sync.main(["test"]) == 0
    assert "succeeded:       True" in capsys.readouterr().out

    assert ztl_sync.main(["deliveries", "--status", "FAILED"]) == 0
    assert "deliv-cli-1" in capsys.readouterr().out

    assert ztl_sync.main(["retry", "deliv-cli-1"]) == 0
    assert ("sub-1", "deliv-cli-1") in ext_ztl.retried_deliveries
    capsys.readouterr()

    rot_file = tmp_path / "ztl-rotated.env"
    assert ztl_sync.main(["rotate-secret", "--secret-out", str(rot_file)]) == 0
    assert "whsec_rotated_sub-1" in rot_file.read_text(encoding="utf-8")
    assert "whsec_rotated_sub-1" not in capsys.readouterr().out

    assert ztl_sync.main(["off"]) == 0
    assert "Deleted ZTL webhook subscription sub-1" in capsys.readouterr().out


# --- 2. Background Sweep Engine (sync_once) -------------------------------------


def test_sync_once_noop_when_ztl_unconfigured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "")
    monkeypatch.setenv("ZTL_TEST_SECRET", "")
    monkeypatch.setenv("ZTL_CLIENT_ID", "")
    monkeypatch.setenv("ZTL_CLIENT_SECRET", "")
    monkeypatch.setenv("ZTL_SECRET", "")
    get_settings.cache_clear()

    sessions, storage = _sessions_and_storage(client)
    fixed_now = datetime(2026, 12, 12, 12, 30, tzinfo=OSLO).astimezone(UTC)
    summary = asyncio.run(ztl_sync.sync_once(sessions, storage, now=fixed_now))
    assert summary == ztl_sync.ZtlSweepSummary()


def test_sync_once_polls_onboardings_payments_consents_and_ais(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)

    # Initiate a domestic payment so it sits in non-final status "Unsigned"
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    pay_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "2500.00",
                    "due_date": tomorrow,
                    "message": "Faktura 100",
                }
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert pay_resp.status_code == 201, pay_resp.text
    instr = pay_resp.json()["instructions"][0]
    ext_pay_id = instr["external_payment_id"]

    # Create a second pending ("venter") consent and put onboarding back to Processing
    # plus set primary consent to expire in 10 days (within RENEWAL_REMINDER_DAYS=14).
    sessions, storage = _sessions_and_storage(client)
    base_now = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)

    async def _seed() -> tuple[int, int]:
        async with sessions() as db:
            ob = await db.scalar(select(BankOnboarding).where(BankOnboarding.company_id == cid))
            assert ob is not None
            ob.status = "Processing"
            ob.international_payments_status = None

            primary_consent = await db.scalar(
                select(BankConsent).where(BankConsent.id == consent_id)
            )
            assert primary_consent is not None
            primary_consent.expires_at = base_now + timedelta(days=10)

            pending_consent = BankConsent(
                company_id=cid,
                provider="ztl",
                external_consent_id="ztl-consent-pending-recent",
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                status=BankConsentStatus.VENTER.value,
                valid_days=180,
                expires_at=base_now + timedelta(days=180),
                created_at=base_now - timedelta(hours=2),
            )
            expired_consent = BankConsent(
                company_id=cid,
                provider="ztl",
                external_consent_id="ztl-consent-already-expired",
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                status=BankConsentStatus.AKTIV.value,
                valid_days=180,
                expires_at=base_now - timedelta(hours=1),
                created_at=base_now - timedelta(days=181),
            )
            db.add_all([pending_consent, expired_consent])
            await db.commit()
            return pending_consent.id, expired_consent.id

    pending_cid, expired_cid = asyncio.run(_seed())

    # Remote ZTL state updates
    ext_ztl.onboarding_status = "Accepted"
    ext_ztl.international_status = "Enabled"
    ext_ztl.payment_statuses[ext_pay_id] = {"status": "Completed", "statusReason": None}
    ext_ztl.consent_status = "VALID"
    ext_ztl.entries = [
        {
            "transactionId": "tx-sweep-1",
            "postedAmount": {"amount": "1500.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-15T08:00:00Z",
            "valueDateTime": f"{YEAR}-03-15T08:00:00Z",
            "debtor": {"name": "Kunde Auto AS"},
            "remittanceInformation": {"unstructured": "Automatisk innbetaling"},
        }
    ]
    ext_ztl.recorded_headers.clear()
    ext_ztl.ais_entry_calls.clear()

    summary = asyncio.run(ztl_sync.sync_once(sessions, storage, now=base_now))
    assert summary.errors == 0
    assert summary.onboardings_updated == 1
    assert summary.payments_updated == 1
    # primary (aktiv -> utlop_snart), pending (venter -> aktiv), expired (aktiv -> utlopt)
    assert summary.consents_updated == 3
    assert summary.consents_expiring_soon == 1
    # Both primary (now utlop_snart) and newly-activated pending consent have linked accounts
    assert summary.accounts_synced >= 1
    assert summary.lines_new == 1
    assert summary.accounts_rate_limited == 0

    # Truthful PSU headers: zero PSU-IP-Address or PSU-User-Agent sent in background sweep!
    assert ext_ztl.recorded_headers
    for hdrs in ext_ztl.recorded_headers:
        assert "psu-ip-address" not in hdrs
        assert "psu-user-agent" not in hdrs

    # Verify DB state updated cleanly
    async def _verify() -> None:
        async with sessions() as db:
            ob = await db.scalar(select(BankOnboarding).where(BankOnboarding.company_id == cid))
            assert ob is not None and ob.status == "Accepted"
            assert ob.international_payments_status == "Enabled"

            pay = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == instr["id"])
            )
            assert pay is not None and pay.status == "Completed"

            c_primary = await db.scalar(select(BankConsent).where(BankConsent.id == consent_id))
            c_pending = await db.scalar(select(BankConsent).where(BankConsent.id == pending_cid))
            c_expired = await db.scalar(select(BankConsent).where(BankConsent.id == expired_cid))
            assert c_primary is not None and c_primary.status == BankConsentStatus.UTLOP_SNART.value
            assert c_pending is not None and c_pending.status == BankConsentStatus.AKTIV.value
            assert c_expired is not None and c_expired.status == BankConsentStatus.UTLOPT.value

            acct = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == acct_id)
            )
            assert acct is not None
            assert acct.last_auto_sync_at is not None
            assert acct.auto_sync_window_count == 1
            assert acct.auto_sync_window_date == date(2026, 12, 12)

    asyncio.run(_verify())


def test_sync_once_defaults_to_twice_daily_at_0015_and_1215_oslo(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    """Default unattended AIS runs at 00:15 and 12:15 Oslo, never in 00:00-00:14."""
    assert get_settings().ztl_auto_sync_max_per_day == 2
    assert ztl_sync._resolve_auto_sync_slots(2, None) == (
        datetime(2026, 1, 1, 0, 15).time(),
        datetime(2026, 1, 1, 12, 15).time(),
    )

    company, _ = _create_company(client)
    cid = company["id"]
    _setup_ready_account(client, ext_ztl, company_id=cid)
    sessions, storage = _sessions_and_storage(client)

    # 00:05 Oslo (before 00:15): must NOT sync yet so 00:00 midnight settlements land first.
    ext_ztl.ais_entry_calls.clear()
    s_midnight = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 12, 0, 5, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_midnight.accounts_synced == 0
    assert s_midnight.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []

    # 00:15 Oslo: overnight slot fires.
    s_night = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 12, 0, 15, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_night.accounts_synced == 1
    assert s_night.accounts_rate_limited == 0
    assert len(ext_ztl.ais_entry_calls) == 1

    # Hourly sweeps / restarts throughout the morning (01:15, 06:15, 12:10) make ZERO calls.
    ext_ztl.ais_entry_calls.clear()
    for hour, minute in ((1, 15), (6, 15), (12, 10)):
        s_wait = asyncio.run(
            ztl_sync.sync_once(
                sessions,
                storage,
                now=datetime(2026, 12, 12, hour, minute, tzinfo=OSLO).astimezone(UTC),
            )
        )
        assert s_wait.accounts_synced == 0
        assert s_wait.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []

    # 12:15 Oslo: midday slot fires (2nd sync of the day).
    s_midday = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 12, 12, 15, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_midday.accounts_synced == 1
    assert s_midday.accounts_rate_limited == 0
    assert len(ext_ztl.ais_entry_calls) == 1

    # Afternoon / evening sweeps (18:15, 23:55) and next-day 00:05 Oslo make ZERO calls.
    ext_ztl.ais_entry_calls.clear()
    for dt_oslo in (
        datetime(2026, 12, 12, 18, 15, tzinfo=OSLO),
        datetime(2026, 12, 12, 23, 55, tzinfo=OSLO),
        datetime(2026, 12, 13, 0, 5, tzinfo=OSLO),
    ):
        s_blocked = asyncio.run(ztl_sync.sync_once(sessions, storage, now=dt_oslo.astimezone(UTC)))
        assert s_blocked.accounts_synced == 0
        assert s_blocked.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []

    # Next-day 00:15 Oslo fires cleanly.
    s_day2 = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 13, 0, 15, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_day2.accounts_synced == 1
    assert s_day2.accounts_rate_limited == 0

    # Late catch-up at 23:30 Oslo defers next-day 00:15 (only 45m later) to avoid bursting.
    s_late_catchup = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 15, 23, 30, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_late_catchup.accounts_synced == 1
    ext_ztl.ais_entry_calls.clear()
    s_too_soon = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 16, 0, 15, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_too_soon.accounts_synced == 0
    assert s_too_soon.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []

    # DST spring-forward day in Europe/Oslo (2027-03-28: 00:15 CET -> 12:15 CEST is 11h).
    dst_night = datetime(2027, 3, 28, 0, 15, tzinfo=OSLO).astimezone(UTC)
    dst_midday = datetime(2027, 3, 28, 12, 15, tzinfo=OSLO).astimezone(UTC)
    assert dst_midday - dst_night == timedelta(hours=11)
    s_dst_night = asyncio.run(ztl_sync.sync_once(sessions, storage, now=dst_night))
    assert s_dst_night.accounts_synced == 1
    s_dst_midday = asyncio.run(ztl_sync.sync_once(sessions, storage, now=dst_midday))
    assert s_dst_midday.accounts_synced == 1


def test_auto_sync_slot_wakeup_and_manual_sync_dedup(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Loop wakes right at Oslo slots and skips a slot when a live manual sync already ran."""
    # At 00:10 Oslo with 3600s sweep interval, wakeup shortens to 00:15:05 (~305s).
    sleep_before_slot = ztl_sync._next_sweep_sleep_seconds(
        3600, now=datetime(2026, 12, 13, 0, 10, 0, tzinfo=OSLO).astimezone(UTC)
    )
    assert sleep_before_slot == pytest.approx(305.0, abs=1.0)

    # At 00:15:05 Oslo, next slot is 12:15 (~12h away), so full 3600s interval applies.
    sleep_after_slot = ztl_sync._next_sweep_sleep_seconds(
        3600, now=datetime(2026, 12, 13, 0, 15, 5, tzinfo=OSLO).astimezone(UTC)
    )
    assert sleep_after_slot == 3600.0

    # Custom Oslo slot override works cleanly.
    monkeypatch.setenv("ZTL_AUTO_SYNC_TIMES_OSLO", "00:20, 13:45")
    get_settings.cache_clear()
    sleep_custom = ztl_sync._next_sweep_sleep_seconds(
        3600, now=datetime(2026, 12, 13, 13, 30, 0, tzinfo=OSLO).astimezone(UTC)
    )
    assert sleep_custom == pytest.approx(905.0, abs=1.0)
    monkeypatch.delenv("ZTL_AUTO_SYNC_TIMES_OSLO", raising=False)
    get_settings.cache_clear()

    # If a user already manually synced inside the 00:15 slot (at 00:20), unattended sweep
    # skips that slot and waits for 12:15.
    company, _ = _create_company(client)
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)
    sessions, storage = _sessions_and_storage(client)

    async def _mark_manual_sync() -> None:
        async with sessions() as db:
            acct = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == acct_id)
            )
            assert acct is not None
            acct.last_synced_at = datetime(2026, 12, 13, 0, 20, tzinfo=OSLO).astimezone(UTC)
            await db.commit()

    asyncio.run(_mark_manual_sync())
    ext_ztl.ais_entry_calls.clear()
    s_skip = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 13, 0, 45, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_skip.accounts_synced == 0
    assert s_skip.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []

    # At 12:15 Oslo, the next scheduled slot runs normally.
    s_next = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 13, 12, 15, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_next.accounts_synced == 1
    assert s_next.accounts_rate_limited == 0


def test_sync_once_enforces_psd2_rts_4_per_day_limit_and_oslo_reset(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZTL_AUTO_SYNC_MAX_PER_DAY", "4")
    get_settings.cache_clear()

    company, _ = _create_company(client)
    cid = company["id"]
    _setup_ready_account(client, ext_ztl, company_id=cid)
    sessions, storage = _sessions_and_storage(client)

    day1_base = datetime(2026, 12, 12, 0, 15, tzinfo=OSLO).astimezone(UTC)

    # First unattended sync at 00:15 succeeds; an immediate restart / hourly sweep 1h later is
    # blocked by the slot + pacing guard with ZERO ZTL AIS calls.
    s1 = asyncio.run(ztl_sync.sync_once(sessions, storage, now=day1_base))
    assert s1.accounts_synced == 1
    assert s1.accounts_rate_limited == 0
    assert s1.errors == 0

    ext_ztl.ais_entry_calls.clear()
    s_burst = asyncio.run(ztl_sync.sync_once(sessions, storage, now=day1_base + timedelta(hours=1)))
    assert s_burst.accounts_synced == 0
    assert s_burst.accounts_rate_limited == 1
    assert s_burst.errors == 0
    assert ext_ztl.ais_entry_calls == []

    # Remaining 3 spaced slots (06:15, 12:15, 18:15 Oslo) all succeed (total 4 on day 1).
    for idx in (1, 2, 3):
        s = asyncio.run(
            ztl_sync.sync_once(sessions, storage, now=day1_base + timedelta(hours=6 * idx))
        )
        assert s.accounts_synced == 1
        assert s.accounts_rate_limited == 0
        assert s.errors == 0

    # 5th unattended AIS call on the same Oslo day must be rate-limited with ZERO ZTL AIS calls.
    ext_ztl.ais_entry_calls.clear()
    s5 = asyncio.run(
        ztl_sync.sync_once(sessions, storage, now=day1_base + timedelta(hours=23, minutes=40))
    )
    assert s5.accounts_synced == 0
    assert s5.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []

    # Next Oslo calendar day at 00:05 still waits for 00:15; at 00:15 it resets cleanly.
    day2_early = datetime(2026, 12, 13, 0, 5, tzinfo=OSLO).astimezone(UTC)
    s_wait = asyncio.run(ztl_sync.sync_once(sessions, storage, now=day2_early))
    assert s_wait.accounts_synced == 0
    assert s_wait.accounts_rate_limited == 1

    day2 = datetime(2026, 12, 13, 0, 15, tzinfo=OSLO).astimezone(UTC)
    s_next = asyncio.run(ztl_sync.sync_once(sessions, storage, now=day2))
    assert s_next.accounts_synced == 1
    assert s_next.accounts_rate_limited == 0
    assert len(ext_ztl.ais_entry_calls) == 1

    # Crossing midnight shortly after a late-evening sync still honours rolling anti-burst pacing.
    late_day2 = datetime(2026, 12, 13, 21, 0, tzinfo=OSLO).astimezone(UTC)
    s_late = asyncio.run(ztl_sync.sync_once(sessions, storage, now=late_day2))
    assert s_late.accounts_synced == 1

    ext_ztl.ais_entry_calls.clear()
    early_day3 = datetime(2026, 12, 14, 0, 30, tzinfo=OSLO).astimezone(UTC)
    s_early = asyncio.run(ztl_sync.sync_once(sessions, storage, now=early_day3))
    assert s_early.accounts_synced == 0
    assert s_early.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []


def test_daily_access_limit_without_psu_logs_warning_and_backs_off(
    client: TestClient,
    ext_ztl: ExtendedFakeZtlServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """PSD2 daily access limit (HTTP 400 ACCESS_DENIED) logs WARNING, returns 429, and backs off."""
    company, _ = _create_company(client)
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)
    sessions, storage = _sessions_and_storage(client)
    ext_acct_id = ext_ztl.accounts[0]["id"]

    # 1. Exact production ZTL response for PSD2 unattended daily limit:
    #    HTTP 400 failure=ACCESS_DENIED reason="Daily access limit reached without PSU presence"
    ext_ztl.entries_error_by_account_id[ext_acct_id] = (
        400,
        {
            "failure": "ACCESS_DENIED",
            "message": "Daily access limit reached without PSU presence",
        },
    )
    t0 = datetime(2026, 12, 13, 7, 58, tzinfo=OSLO).astimezone(UTC)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.ztl"):
        s_limited = asyncio.run(ztl_sync.sync_once(sessions, storage, now=t0))

    assert s_limited.errors == 0
    assert s_limited.accounts_synced == 0
    assert s_limited.accounts_rate_limited == 1
    ztl_logs = [r for r in caplog.records if r.name == "myntos.integrations.ztl"]
    assert ztl_logs, "Expected WARNING record for PSD2 daily access limit refusal"
    assert all(r.levelno == logging.WARNING for r in ztl_logs)

    # 1 hour later, the persisted backoff prevents hammering ZTL again.
    ext_ztl.ais_entry_calls.clear()
    s_retry_soon = asyncio.run(ztl_sync.sync_once(sessions, storage, now=t0 + timedelta(hours=1)))
    assert s_retry_soon.errors == 0
    assert s_retry_soon.accounts_synced == 0
    assert s_retry_soon.accounts_rate_limited == 1
    assert ext_ztl.ais_entry_calls == []

    # Direct API call while bank reports daily limit returns 429 + Retry-After in nb and en.
    resp_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
    )
    assert resp_nb.status_code == 429, resp_nb.text
    assert resp_nb.json()["code"] == "open_banking_rate_limited"
    assert "Retry-After" in resp_nb.headers
    assert "daglige grense" in resp_nb.json()["detail"]

    resp_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
        headers={"Accept-Language": "en"},
    )
    assert resp_en.status_code == 429, resp_en.text
    assert resp_en.json()["code"] == "open_banking_rate_limited"
    assert "daily limit" in resp_en.json()["detail"]

    # After the next scheduled slot + pacing window passes (next day 00:15 Oslo) and the
    # bank unlocks, background sync resumes cleanly.
    ext_ztl.entries_error_by_account_id.pop(ext_acct_id, None)
    s_recovered = asyncio.run(
        ztl_sync.sync_once(
            sessions, storage, now=datetime(2026, 12, 14, 0, 15, tzinfo=OSLO).astimezone(UTC)
        )
    )
    assert s_recovered.errors == 0
    assert s_recovered.accounts_synced == 1
    assert s_recovered.accounts_rate_limited == 0

    # 2. Non-rate-limit ACCESS_DENIED MUST remain logged at ERROR and counted as an error.
    ext_ztl.entries_error_by_account_id[ext_acct_id] = (
        400,
        {
            "failure": "ACCESS_DENIED",
            "message": "PSU does not have permission for this account",
        },
    )
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.ztl"):
        s_denied = asyncio.run(
            ztl_sync.sync_once(
                sessions, storage, now=datetime(2026, 12, 14, 12, 15, tzinfo=OSLO).astimezone(UTC)
            )
        )

    assert s_denied.errors == 1
    assert s_denied.accounts_synced == 0
    err_logs = [
        r
        for r in caplog.records
        if r.name == "myntos.integrations.ztl" and r.levelno >= logging.ERROR
    ]
    assert err_logs, "Non-rate-limit ACCESS_DENIED must stay at ERROR"
    ext_ztl.entries_error_by_account_id.pop(ext_acct_id, None)


def test_sync_once_isolates_per_account_ais_errors(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    sess = register(client)
    company_a, _ = _create_company(
        client, orgnr=ORGNR_A, name="Failing Bank AS", bank_account=ACCOUNT, session=sess
    )
    company_b, _ = _create_company(
        client, orgnr=ORGNR_B, name="Healthy Bank AS", bank_account=ACCOUNT_SECOND, session=sess
    )
    ext_ztl.accounts = [
        {
            "id": "ztl-acct-fail",
            "name": "Feilkonto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT,
            "country": "NO",
            "type": "CURRENT",
            "currency": "NOK",
            "ownerName": "Failing Bank AS",
        }
    ]
    _setup_ready_account(client, ext_ztl, company_id=company_a["id"])

    ext_ztl.accounts = [
        {
            "id": "ztl-acct-ok",
            "name": "Frisk konto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT_SECOND,
            "country": "NO",
            "type": "CURRENT",
            "currency": "NOK",
            "ownerName": "Healthy Bank AS",
        }
    ]
    _setup_ready_account(client, ext_ztl, company_id=company_b["id"])

    ext_ztl.fail_entries_for_account_ids.add("ztl-acct-fail")
    ext_ztl.entries_by_account_id["ztl-acct-ok"] = [
        {
            "transactionId": "tx-ok-sweep",
            "postedAmount": {"amount": "750.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-18T08:00:00Z",
            "valueDateTime": f"{YEAR}-03-18T08:00:00Z",
            "debtor": {"name": "Betaler AS"},
        }
    ]

    sessions, storage = _sessions_and_storage(client)
    fixed_now = datetime(2026, 12, 12, 12, 30, tzinfo=OSLO).astimezone(UTC)
    summary = asyncio.run(ztl_sync.sync_once(sessions, storage, now=fixed_now))
    assert summary.errors == 1
    assert summary.accounts_synced == 1
    assert summary.lines_new == 1


def test_sync_once_respects_auto_sync_disabled_and_paid_plan_gate(
    client: TestClient,
    ext_ztl: ExtendedFakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id, _ = _setup_ready_account(client, ext_ztl, company_id=cid)
    sessions, storage = _sessions_and_storage(client)

    # Toggle auto_sync_enabled=False via API
    toggled = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}/autosynk",
        json={"auto_sync_enabled": False},
    )
    assert toggled.status_code == 200, toggled.text
    assert toggled.json()["auto_sync_enabled"] is False

    fixed_now = datetime(2026, 12, 12, 12, 30, tzinfo=OSLO).astimezone(UTC)
    ext_ztl.ais_entry_calls.clear()
    s_disabled = asyncio.run(ztl_sync.sync_once(sessions, storage, now=fixed_now))
    assert s_disabled.accounts_synced == 0
    assert s_disabled.accounts_rate_limited == 0
    assert ext_ztl.ais_entry_calls == []

    # Re-enable auto_sync_enabled=True, then enforce paid-plan gate -> skipped cleanly
    re_enabled = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}/autosynk",
        json={"auto_sync_enabled": True},
    )
    assert re_enabled.status_code == 200
    assert re_enabled.json()["auto_sync_enabled"] is True

    async def _deny_plan(db: Any, company_id: int, *, now: Any = None) -> ext.OpenBankingPlanPolicy:
        return ext.OpenBankingPlanPolicy(allowed=False, plan_code="free")

    monkeypatch.setenv("ZTL_REQUIRE_PAID_PLAN", "true")
    monkeypatch.setattr(ext, "open_banking_plan_policy", _deny_plan)
    get_settings.cache_clear()

    s_gated = asyncio.run(ztl_sync.sync_once(sessions, storage, now=fixed_now))
    assert s_gated.accounts_synced == 0
    assert s_gated.errors == 0
    assert ext_ztl.ais_entry_calls == []


# --- 3. API Routes: autosynk toggle, synkroniser-alle, isolation & agent keys ---


def test_sync_all_accounts_isolation_errors_and_kid_invoice_matches(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]

    # Register a second bank account on the company
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": ACCOUNT_SECOND, "label": "Sparekonto"},
    )
    assert added.status_code == 201, added.text

    # Issue a real customer invoice so we have a valid KID matching an open invoice
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "party_id": "K-PSD2",
            "name": "Kunde PSD2 AS",
            "orgnr": CUSTOMER_ORGNR,
        },
    )
    assert party.status_code == 201, party.text
    draft = create_draft(
        client,
        cid,
        party_id=party.json()["id"],
        issue_date=f"{YEAR}-03-01",
        due_date=f"{YEAR}-03-15",
        payment_reference_auto=True,
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code in (200, 201), issued.text
    invoice_kid = issued.json()["payment_reference"]
    invoice_gross = issued.json()["gross_total"]

    # Bank returns 3 accounts under this consent:
    # 1) ztl-acct-1 (linked to ACCOUNT) -> succeeds with 1 matching KID payment + 1 regular payment
    # 2) ztl-acct-2 (linked to ACCOUNT_SECOND) -> fails upstream with HTTP 502
    # 3) ztl-acct-unlinked (not registered on company) -> skipped cleanly
    ext_ztl.accounts = [
        {
            "id": "ztl-acct-1",
            "name": "Driftskonto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT,
            "iban": f"NO65{ACCOUNT}",
            "country": "NO",
            "type": "CURRENT",
            "currency": "NOK",
            "ownerName": "PSD2 Test AS",
        },
        {
            "id": "ztl-acct-2",
            "name": "Sparekonto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT_SECOND,
            "iban": f"NO65{ACCOUNT_SECOND}",
            "country": "NO",
            "type": "SAVINGS",
            "currency": "NOK",
            "ownerName": "PSD2 Test AS",
        },
        {
            "id": "ztl-acct-unlinked",
            "name": "Uregistrert konto",
            "bic": "DNBANOKK",
            "bban": ACCOUNT_UNLINKED,
            "country": "NO",
            "type": "CURRENT",
            "currency": "NOK",
            "ownerName": "PSD2 Test AS",
        },
    ]
    ext_ztl.entries_by_account_id["ztl-acct-1"] = [
        {
            "transactionId": "tx-kid-match",
            "postedAmount": {"amount": invoice_gross, "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-16T09:00:00Z",
            "valueDateTime": f"{YEAR}-03-16T09:00:00Z",
            "debtor": {"name": "Kunde PSD2 AS"},
            "remittanceInformation": {"reference": invoice_kid},
        },
        {
            "transactionId": "tx-no-kid",
            "postedAmount": {"amount": "450.00", "currency": "NOK"},
            "type": "Debit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-16T10:00:00Z",
            "valueDateTime": f"{YEAR}-03-16T10:00:00Z",
            "creditor": {"name": "Kontorrekvisita AS"},
            "remittanceInformation": {"unstructured": "Rekvisita"},
        },
    ]
    ext_ztl.fail_entries_for_account_ids.add("ztl-acct-2")

    # Onboard, grant consent, discover all 3 accounts
    ext_ztl.onboarding_status = "Accepted"
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding",
            json={"redirect_url": "https://myntos.no/betalinger/"},
            headers={"User-Agent": BROWSER_UA},
        ).status_code
        == 201
    )
    ext_ztl.consent_status = "VALID"
    consent_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DNBANOKK",
            "bank_user_id": "TX99999",
            "redirect_uri": "https://myntos.no/betalinger/",
            "valid_days": 180,
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert consent_resp.status_code == 201, consent_resp.text
    assert consent_resp.json()["auto_sync_enabled"] is True

    # Run POST .../synkroniser-alle
    sync_all = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_all.status_code == 200, sync_all.text
    body = sync_all.json()
    assert body["company_id"] == cid
    assert body["accounts_synced"] == 1
    assert body["accounts_skipped"] == 1
    assert body["accounts_failed"] == 1
    assert body["total_lines_new"] == 2
    assert body["total_lines_known"] == 0
    assert body["kid_invoice_matches_count"] == 1
    assert body["auto_settled_invoices_count"] == 1
    assert body["auto_settled_supplier_invoices_count"] == 0
    by_status = {r["status"]: r for r in body["results"]}
    assert set(by_status) == {"synced", "skipped", "error"}
    assert by_status["synced"]["auto_settled_invoices_count"] == 1
    assert by_status["error"]["error_code"] == "open_banking_remote"
    assert by_status["skipped"]["error_code"] == "unknown_statement_account"

    # The exact KID + exact amount invoice is immediately marked "betalt"
    inv_after = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}")
    assert inv_after.status_code == 200, inv_after.text
    assert inv_after.json()["payment_state"] == "betalt"
    assert Decimal(inv_after.json()["outstanding"]) == Decimal("0.00")

    # Re-running sync-all is idempotent: 0 new lines, 2 known lines, 0 newly settled
    ext_ztl.fail_entries_for_account_ids.clear()
    ext_ztl.entries_by_account_id["ztl-acct-2"] = [
        {
            "transactionId": "tx-acct2-1",
            "postedAmount": {"amount": "5000.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-17T10:00:00Z",
            "valueDateTime": f"{YEAR}-03-17T10:00:00Z",
            "debtor": {"name": "Renteinntekt"},
        }
    ]
    sync_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_again.status_code == 200, sync_again.text
    body2 = sync_again.json()
    assert body2["accounts_synced"] == 2
    assert body2["accounts_skipped"] == 1
    assert body2["accounts_failed"] == 0
    assert body2["total_lines_new"] == 1
    assert body2["total_lines_known"] == 2
    assert body2["auto_settled_invoices_count"] == 0


def test_autosynk_and_sync_all_company_isolation_roles_and_agent_keys(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    sess = register(client)
    company_a, _ = _create_company(client, orgnr=ORGNR_A, name="Selskap A AS", session=sess)
    company_b, _ = _create_company(client, orgnr=ORGNR_B, name="Selskap B AS", session=sess)
    cid_a = company_a["id"]
    cid_b = company_b["id"]

    consent_a, _ = _setup_ready_account(client, ext_ztl, company_id=cid_a)

    # Cross-company 404 isolation: toggling company A's consent through company B's URL -> 404
    cross = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
    )
    assert cross.status_code == 404, cross.text

    # Company B's synkroniser-alle sees zero accounts (never touches company A's accounts)
    sync_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_b.status_code == 200, sync_b.text
    assert sync_b.json()["accounts_synced"] == 0
    assert sync_b.json()["results"] == []

    # Agent key scopes & approval holds
    read_hdr = agent_header(client, cid_a, scopes=("read",))
    write_hdr = agent_header(client, cid_a, scopes=("read", "write"))
    post_hdr = agent_header(client, cid_a, scopes=("read", "write", "post"))
    ask_hdr = agent_header(client, cid_a, scopes=("read",), approval_scopes=("write", "post"))

    # Read-only key refused on both routes (403 missing_scope)
    r_auto_ro = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
        headers=read_hdr,
    )
    assert r_auto_ro.status_code == 403
    assert r_auto_ro.json()["code"] == "missing_scope"

    r_sync_ro = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers=read_hdr,
    )
    assert r_sync_ro.status_code == 403
    assert r_sync_ro.json()["code"] == "missing_scope"

    # Write key waits for PSD2 approval by default; once allowed for future, autosynk runs directly
    r_auto_w_held = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
        headers=write_hdr,
    )
    assert r_auto_w_held.status_code == 202, r_auto_w_held.text
    assert r_auto_w_held.json()["code"] == "approval_pending"
    r_auto_w_done = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/godkjenninger/{r_auto_w_held.json()['approval_id']}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert r_auto_w_done.status_code == 200, r_auto_w_done.text
    assert r_auto_w_done.json()["status"] == "done"
    assert r_auto_w_done.json()["result"]["auto_sync_enabled"] is False

    # Subsequent call with write key runs directly now that ongoing PSD2 access is enabled
    r_auto_w = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": False},
        headers=write_hdr,
    )
    assert r_auto_w.status_code == 200, r_auto_w.text
    assert r_auto_w.json()["auto_sync_enabled"] is False

    r_sync_w = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers=write_hdr,
    )
    assert r_sync_w.status_code == 403
    assert r_sync_w.json()["code"] == "missing_scope"

    # Approval-gated key gets 202 approval_pending on both routes
    r_auto_ask = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": True},
        headers=ask_hdr,
    )
    assert r_auto_ask.status_code == 202, r_auto_ask.text
    assert r_auto_ask.json()["code"] == "approval_pending"

    r_sync_ask = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers=ask_hdr,
    )
    assert r_sync_ask.status_code == 202, r_sync_ask.text
    assert r_sync_ask.json()["code"] == "approval_pending"

    # Full post key waits for PSD2 approval by default; once allowed for future, runs directly
    r_sync_p_held = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={**post_hdr, "User-Agent": BROWSER_UA},
    )
    assert r_sync_p_held.status_code == 202, r_sync_p_held.text
    assert r_sync_p_held.json()["code"] == "approval_pending"
    r_sync_p_done = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/godkjenninger/{r_sync_p_held.json()['approval_id']}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert r_sync_p_done.status_code == 200, r_sync_p_done.text
    assert r_sync_p_done.json()["status"] == "done"
    assert r_sync_p_done.json()["result"]["accounts_synced"] == 1

    r_sync_p = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={**post_hdr, "User-Agent": BROWSER_UA},
    )
    assert r_sync_p.status_code == 200, r_sync_p.text
    assert r_sync_p.json()["accounts_synced"] == 1

    # Member role (ledger:write, no organization:manage) can synkroniser-alle, refused on autosynk
    join_company(client, cid_a, email="medlem-psd2@example.no", role="member")
    member_auto = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}/autosynk",
        json={"auto_sync_enabled": True},
    )
    assert member_auto.status_code == 403

    member_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/synkroniser-alle",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert member_sync.status_code == 200, member_sync.text


def test_ais_sync_auto_settles_exact_kid_and_respects_safety_guards(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    """Exact KID + exact amount auto-settles customer and supplier invoices safely,
    while partial payments, overpayments, duplicate KIDs, competing bank vouchers,
    previously reversed invoices, and locked periods stay unmatched for human review.
    """
    company, _ = _create_company(client)
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "party_id": "K-AUTO",
            "name": "Auto Kunde AS",
            "orgnr": CUSTOMER_ORGNR,
        },
    )
    assert customer.status_code == 201, customer.text
    cust_id = customer.json()["id"]

    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "party_id": "L-AUTO",
            "name": "Auto Leverandør AS",
            "orgnr": ORGNR_B,
        },
    )
    assert supplier.status_code == 201, supplier.text
    supp_id = supplier.json()["id"]

    def _issue_invoice(price: str, issued: str, due: str, kid: str | None = None) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if kid is not None:
            extra["payment_reference"] = kid
        else:
            extra["payment_reference_auto"] = True
        draft = create_draft(
            client,
            cid,
            party_id=cust_id,
            issue_date=issued,
            due_date=due,
            lines=[
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": price,
                    "tax_code": "3",
                }
            ],
            **extra,
        )
        res = issue(client, cid, draft["id"])
        assert res.status_code in (200, 201), res.text
        return cast(dict[str, Any], res.json())

    # 1) Structured KID + exact amount -> auto-settles
    inv_exact = _issue_invoice("1000.00", f"{YEAR}-03-01", f"{YEAR}-03-15")
    # 2) KID in unstructured message (no structured reference) + exact amount -> auto-settles
    inv_remit = _issue_invoice("2000.00", f"{YEAR}-03-02", f"{YEAR}-03-16")
    # 3) Partial payment -> must NOT auto-settle
    inv_partial = _issue_invoice("1600.00", f"{YEAR}-03-03", f"{YEAR}-03-17")
    # 4) Overpayment -> must NOT auto-settle
    inv_over = _issue_invoice("800.00", f"{YEAR}-03-04", f"{YEAR}-03-18")
    # 5) Duplicate KID on two open invoices -> NEITHER auto-settles
    inv_dup_1 = _issue_invoice("400.00", f"{YEAR}-03-05", f"{YEAR}-03-19", kid="9900112233")
    inv_dup_2 = _issue_invoice("400.00", f"{YEAR}-03-05", f"{YEAR}-03-19", kid="9900112233")
    # 6) Competing unmatched bank voucher on 1920 -> must NOT double-post
    inv_competing = _issue_invoice("600.00", f"{YEAR}-03-06", f"{YEAR}-03-20")
    competing_cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{YEAR}-03-20",
            "gross_amount": inv_competing["gross_total"],
            "description": "Allerede ført manuelt",
            "payment_method": "bank",
        },
    )
    assert competing_cf.status_code == 201, competing_cf.text
    # 7) Invoice whose prior payment was reversed by a human -> must NOT re-settle
    inv_reversed = _issue_invoice("500.00", f"{YEAR}-03-07", f"{YEAR}-03-21")
    pay_then_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_reversed['id']}/innbetalinger",
        json={
            "paid_on": f"{YEAR}-03-10",
            "amount": inv_reversed["gross_total"],
            "payment_method": "bank",
        },
    )
    assert pay_then_rev.status_code == 201, pay_then_rev.text
    rev_tx_id = pay_then_rev.json()["payments"][0]["voucher_id"]
    rev_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{rev_tx_id}/reversal",
        json={},
    )
    assert rev_resp.status_code == 201, rev_resp.text
    # 8) Locked period (January) -> must safely skip without failing sync
    inv_locked = _issue_invoice("300.00", f"{YEAR}-01-05", f"{YEAR}-01-19")
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 1, "notat": "Låst januar"},
    )
    assert lock_resp.status_code == 200, lock_resp.text

    # 9) Open supplier invoice with KID -> outgoing exact KID + exact amount auto-settles
    supp_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supp_id,
            "invoice_number": "SUPP-KID-1",
            "invoice_date": f"{YEAR}-03-01",
            "due_date": f"{YEAR}-03-20",
            "payment_reference": "7788990011",
            "type_code": "kontorrekvisita",
            "gross_amount": "3125.00",
            "tax_code": "1",
        },
    )
    assert supp_inv.status_code == 201, supp_inv.text
    supp_inv_id = supp_inv.json()["id"]

    ext_ztl.entries = [
        {
            "transactionId": "tx-exact",
            "postedAmount": {"amount": inv_exact["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-14T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_exact["payment_reference"]},
        },
        {
            "transactionId": "tx-remit",
            "postedAmount": {"amount": inv_remit["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-15T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {
                "unstructured": f"Betaling KID {inv_remit['payment_reference']}"
            },
        },
        {
            "transactionId": "tx-partial",
            "postedAmount": {"amount": "1000.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-16T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_partial["payment_reference"]},
        },
        {
            "transactionId": "tx-over",
            "postedAmount": {"amount": "1200.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-17T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_over["payment_reference"]},
        },
        {
            "transactionId": "tx-dup",
            "postedAmount": {"amount": inv_dup_1["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-18T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": "9900112233"},
        },
        {
            "transactionId": "tx-competing",
            "postedAmount": {"amount": inv_competing["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-20T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_competing["payment_reference"]},
        },
        {
            "transactionId": "tx-reversed",
            "postedAmount": {"amount": inv_reversed["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-21T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_reversed["payment_reference"]},
        },
        {
            "transactionId": "tx-locked",
            "postedAmount": {"amount": inv_locked["gross_total"], "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-01-18T09:00:00Z",
            "debtor": {"name": "Auto Kunde AS"},
            "remittanceInformation": {"reference": inv_locked["payment_reference"]},
        },
        {
            "transactionId": "tx-supp-exact",
            "postedAmount": {"amount": "3125.00", "currency": "NOK"},
            "type": "Debit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-19T09:00:00Z",
            "creditor": {"name": "Auto Leverandør AS"},
            "remittanceInformation": {"reference": "7788990011"},
        },
    ]

    sync_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={"from_date": f"{YEAR}-01-01", "to_date": f"{YEAR}-03-31"},
        headers={"User-Agent": BROWSER_UA},
    )
    assert sync_resp.status_code == 200, sync_resp.text
    data = sync_resp.json()
    assert data["lines_new"] == 9
    assert data["auto_settled_invoices_count"] == 2
    assert data["auto_settled_supplier_invoices_count"] == 1

    def _inv_state(doc_id: int) -> str:
        r = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}")
        assert r.status_code == 200, r.text
        return str(r.json()["payment_state"])

    # Auto-settled invoices are now "betalt"
    assert _inv_state(inv_exact["id"]) == "betalt"
    assert _inv_state(inv_remit["id"]) == "betalt"

    # Every safety-guarded invoice stayed "ubetalt"
    assert _inv_state(inv_partial["id"]) == "ubetalt"
    assert _inv_state(inv_over["id"]) == "ubetalt"
    assert _inv_state(inv_dup_1["id"]) == "ubetalt"
    assert _inv_state(inv_dup_2["id"]) == "ubetalt"
    assert _inv_state(inv_competing["id"]) == "ubetalt"
    assert _inv_state(inv_reversed["id"]) == "ubetalt"
    assert _inv_state(inv_locked["id"]) == "ubetalt"

    # Supplier invoice is now "betalt"
    supp_after = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{supp_inv_id}")
    assert supp_after.status_code == 200, supp_after.text
    assert supp_after.json()["payment_state"] == "betalt"

    # Unlock January and re-sync same identical snapshot: tx-locked now auto-settles!
    unlock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": YEAR, "maaned": 1, "begrunnelse": "Skal avstemme innbetaling"},
    )
    assert unlock_resp.status_code == 200, unlock_resp.text
    resync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={"from_date": f"{YEAR}-01-01", "to_date": f"{YEAR}-03-31"},
        headers={"User-Agent": BROWSER_UA},
    )
    assert resync.status_code == 200, resync.text
    assert resync.json()["lines_new"] == 0
    assert resync.json()["auto_settled_invoices_count"] == 1
    assert _inv_state(inv_locked["id"]) == "betalt"


def test_sync_all_only_if_stale_minutes_skips_fresh_and_syncs_stale(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    """Automatic on-visit sync skips freshly synced accounts and incrementally syncs stale ones."""
    company, _ = _create_company(client)
    cid = company["id"]
    _consent_id, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)

    # First call (never synced yet -> stale) fetches transactions from ZTL.
    ext_ztl.ais_entry_calls.clear()
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={"only_if_stale_minutes": 15},
        headers={"User-Agent": BROWSER_UA},
    )
    assert first.status_code == 200, first.text
    assert first.json()["accounts_synced"] == 1
    assert first.json()["accounts_skipped"] == 0
    assert len(ext_ztl.ais_entry_calls) == 1

    # Immediate second call with only_if_stale_minutes=15 skips without hitting ZTL.
    ext_ztl.ais_entry_calls.clear()
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={"only_if_stale_minutes": 15},
        headers={"User-Agent": BROWSER_UA},
    )
    assert second.status_code == 200, second.text
    sdata = second.json()
    assert sdata["accounts_synced"] == 0
    assert sdata["accounts_skipped"] == 1
    assert sdata["results"][0]["error_code"] == "already_fresh"
    assert ext_ztl.ais_entry_calls == []

    # Age last_synced_at beyond 15 minutes -> next call fetches incrementally.
    sessions, _storage = _sessions_and_storage(client)

    async def _age_account() -> None:
        async with sessions() as db:
            acct = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == acct_id)
            )
            assert acct is not None
            acct.last_synced_at = datetime.now(UTC) - timedelta(minutes=30)
            await db.commit()

    asyncio.run(_age_account())
    third = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle",
        json={"only_if_stale_minutes": 15},
        headers={"User-Agent": BROWSER_UA},
    )
    assert third.status_code == 200, third.text
    assert third.json()["accounts_synced"] == 1
    assert len(ext_ztl.ais_entry_calls) == 1


def test_background_sweep_auto_links_matching_company_bank_account_by_bban(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    """Background sweep links an unlinked connected account matching a registered BBAN."""
    company, _ = _create_company(client)
    cid = company["id"]
    _consent_id, acct_id = _setup_ready_account(client, ext_ztl, company_id=cid)
    sessions, storage = _sessions_and_storage(client)

    async def _unlink_account() -> None:
        async with sessions() as db:
            acct = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == acct_id)
            )
            assert acct is not None
            acct.company_bank_account_id = None
            acct.bban = ACCOUNT
            await db.commit()

    asyncio.run(_unlink_account())
    fixed_now = datetime(2026, 12, 12, 12, 30, tzinfo=OSLO).astimezone(UTC)
    summary = asyncio.run(ztl_sync.sync_once(sessions, storage, now=fixed_now))
    assert summary.accounts_synced == 1
    assert summary.errors == 0

    async def _check_linked() -> int | None:
        async with sessions() as db:
            acct = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == acct_id)
            )
            assert acct is not None
            return acct.company_bank_account_id

    assert asyncio.run(_check_linked()) is not None
