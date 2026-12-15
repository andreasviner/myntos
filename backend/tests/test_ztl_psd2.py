"""Comprehensive offline tests for ZTL Payment V2 PSD2 / Open Banking integration.

Covers all 35 ZTL Acceptance Test scripts plus security, billing, and privacy invariants:
- OAuth2 token caching, single 401 refresh retry, and environment endpoint separation.
- Paid-tier production gating (allowed in sandbox, blocked on free tier in production,
  allowed on paid tier in production).
- Onboarding lifecycle (#1-#3): start, fresh resume URL, 409 COMPANY_ALREADY_EXISTS,
  signer list stripping personalNumber, cancel -> Rejected -> restart, and international
  payments enablement.
- Consent lifecycle (#4-#5): payment without consent -> 409, Danske Bank branch check,
  truthful PSU header forwarding, polling VALID auto-discovers accounts, and revoke.
- AIS (#6-#8): real-time booked/available balance, booked transaction sync into
  BankStatement/BankStatementLine with camt.dedup_keys (zero duplicates on re-sync,
  pending skipped, unregistered account -> 422).
- Domestic payments & baskets (#9-#23): single KID/message, 4-eyes PartlySigned 2nd
  approval, BankID abort/retry, ERP cancel (ACCEPTED & AUTHORIZATION_REQUIRED SCA),
  nettbank cancel reflected on poll, maxBasketSize check, InsufficientFunds preserved,
  partial basket failure isolation, invalid account / past due date -> 422, and sending
  from an approved PaymentBatch.
- Payroll (#24-#28): Oslo-time 11:00 same-day cutoff, next-day execution window,
  automatic split of domestic NOK payroll vs international salary (2 separate SCAs),
  and available-balance warning.
- International/FX (#29-#35): binding FX terms guard, expired quote -> 409 + refresh,
  mixed SPOT + FWD + domestic basket, FWD cancel fee confirmation, Friday 16:00-23:00
  Monday execution notice, weekend Fri 23:00-Mon 08:00 closure -> 422, and SPOT balance
  warning.
- Signed inbound webhook POST /api/v1/webhooks/ztl: 503 unconfigured, 401 invalid
  HMAC/stale timestamp/bad bearer, 200 webhook.test, idempotent duplicate event_id,
  out-of-order occurredAt ignored, and onboarding/payment/payroll status updates.
- Human-only agent enforcement (403 not_for_agent_keys) & cross-company 404 isolation.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos import ext
from myntos.core.config import get_settings
from myntos.integrations import ztl, ztl_service
from tests.conftest import agent_header, register, write
from tests.test_bank_api import ACCOUNT, YEAR

OSLO = ZoneInfo("Europe/Oslo")
ORGNR_A = "910000004"
ORGNR_B = "910000012"
CREDITOR_NO = "12345678903"
CREDITOR_NO_2 = "98765432103"
CREDITOR_DE_IBAN = "DE89370400440532013000"
VALID_KID = "2026112512"
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) MyntosTest/1.0"


def _create_company(
    client: TestClient,
    *,
    orgnr: str = ORGNR_A,
    name: str = "PSD2 Test AS",
    bank_account: str | None = ACCOUNT,
    session: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    sess = session or register(client)
    body: dict[str, Any] = {
        "organization_id": sess["memberships"][0]["organization_id"],
        "orgnr": orgnr,
        "name": name,
        "first_financial_year": YEAR,
        "vat_registered": True,
    }
    if bank_account is not None:
        body["bank_account"] = bank_account
    resp = write(client, "POST", "/api/v1/companies", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json(), sess


@dataclass
class FakeZtlServer:
    """Deterministic in-memory ZTL Payment V2 HTTP mock for httpx.MockTransport."""

    token_calls: int = 0
    fail_first_api_401: bool = False
    recorded_headers: list[dict[str, str]] = field(default_factory=list)
    recorded_requests: list[tuple[str, str, Any]] = field(default_factory=list)

    # Mutable state for test scenarios
    onboarding_counter: int = 0
    onboarding_already_exists: bool = False
    onboarding_status: str = "AwaitingCustomerAction"
    onboarding_signers: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "name": "Kari Daglig Leder",
                "personalNumber": "01018012345",
                "status": "Unsigned",
                "signingUrl": "https://onboarding.sandbox.ztlpay-test.io/sign/kari",
            }
        ]
    )
    international_status: str = "NotEnabled"

    consent_counter: int = 0
    consent_status: str = "AWAITING_AUTHORIZATION"
    accounts: list[dict[str, Any]] = field(
        default_factory=lambda: [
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
            }
        ]
    )
    booked_balance: str = "150000.00"
    available_balance: str = "145000.00"
    balance_currency: str = "NOK"
    entries: list[dict[str, Any]] = field(default_factory=list)

    payment_counter: int = 0
    approval_counter: int = 0
    payroll_counter: int = 0
    fail_payment_for_account: str | None = None
    # Optional (creditor_account, failure_code, message) simulating ZTL/bank rejecting OCR/KID
    # on a domestic payment while accepting a plain message payment to the same account.
    reject_ocr_for_account: tuple[str, str, str] | None = None
    payment_statuses: dict[str, dict[str, Any]] = field(default_factory=dict)
    payroll_statuses: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    cancel_mode: str = "ACCEPTED"  # or "AUTHORIZATION_REQUIRED"
    quote_ttl_seconds: int = 180
    supported_banks_no: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "bic": "DNBANOKK",
                "countryCode": "NO",
                "name": "DNB",
                "supportedProducts": [
                    "ACCOUNT_SERVICE",
                    "PAYMENT_DOMESTIC",
                    "PAYMENT_INTERNATIONAL",
                    "PAYROLL",
                ],
                "constraints": {
                    "maxBasketSize": 3,
                    "maxInformationFieldLength": 35,
                    "maxUnstructuredRemittanceInfoLength": 107,
                    "cancelSCARequired": False,
                    "aisMaxDateRangeMonths": 12,
                    "aisMaxDateRangeNote": "Opptil 12 mnd etter nytt samtykke",
                },
            },
            {
                "bic": "DABANO22",
                "countryCode": "NO",
                "name": "Danske Bank",
                "supportedProducts": ["ACCOUNT_SERVICE", "PAYMENT_DOMESTIC"],
                "branches": [
                    {
                        "name": "Danske Bank Business eBanking",
                        "branch": "EBANKING",
                        "constraints": {
                            "maxBasketSize": 5,
                            "maxInformationFieldLength": 35,
                            "maxUnstructuredRemittanceInfoLength": 107,
                            "cancelSCARequired": True,
                        },
                    },
                    {
                        "name": "Danske Bank District",
                        "branch": "DISTRICT",
                        "constraints": {
                            "maxBasketSize": 50,
                            "maxInformationFieldLength": 35,
                            "maxUnstructuredRemittanceInfoLength": 107,
                            "cancelSCARequired": True,
                        },
                    },
                ],
            },
        ]
    )

    def _json_body(self, request: httpx.Request) -> Any:
        if not request.content:
            return None
        try:
            return json.loads(request.content.decode("utf-8"))
        except ValueError:
            return None

    def handle_oidc(self, request: httpx.Request) -> httpx.Response:
        self.token_calls += 1
        return httpx.Response(
            200,
            json={
                "access_token": f"fake-token-{self.token_calls}",
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        )

    def handle_api(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method.upper()
        body = self._json_body(request)
        headers_lower = {k.lower(): v for k, v in request.headers.items()}
        self.recorded_headers.append(headers_lower)
        self.recorded_requests.append((method, path, body))

        if self.fail_first_api_401:
            self.fail_first_api_401 = False
            return httpx.Response(401, json={"message": "Token expired"})

        req_headers = {"ztl-request-id": f"ztl-req-{len(self.recorded_requests)}"}

        # Discovery
        if method == "GET" and path.startswith("/api/v2/banks/") and path.endswith("/supported"):
            return httpx.Response(200, json=self.supported_banks_no, headers=req_headers)
        if method == "GET" and path == "/api/country":
            return httpx.Response(
                200,
                json=[
                    {"countryCode": "NO", "countryName": "Norway"},
                    {"countryCode": "DE", "countryName": "Germany"},
                    {"countryCode": "SE", "countryName": "Sweden"},
                ],
                headers=req_headers,
            )
        if method == "GET" and path == "/api/currencies":
            return httpx.Response(
                200,
                json=[
                    {
                        "code": "EUR",
                        "currencyName": "Euro",
                        "isoScale": 2,
                        "symbol": "€",
                        "maxForwardTransactionAmount": "500000.00",
                    },
                    {
                        "code": "USD",
                        "currencyName": "US Dollar",
                        "isoScale": 2,
                        "symbol": "$",
                        "maxForwardTransactionAmount": "500000.00",
                    },
                ],
                headers=req_headers,
            )
        if (
            method == "GET"
            and path.startswith("/api/country/")
            and path.endswith("/paymentrequirement")
        ):
            return httpx.Response(
                200, json={"ibanRequired": True, "bicRequired": True}, headers=req_headers
            )
        if method == "GET" and path.startswith("/api/v2/payments/regulatory-reporting/codes/"):
            return httpx.Response(
                200, json=[{"code": "10", "description": "Varer"}], headers=req_headers
            )

        # Onboarding
        if method == "POST" and path == "/onboarding":
            if self.onboarding_already_exists:
                return httpx.Response(
                    409,
                    json={"failure": "COMPANY_ALREADY_EXISTS", "message": "Already exists"},
                    headers=req_headers,
                )
            self.onboarding_counter += 1
            oid = f"onb-{self.onboarding_counter}"
            return httpx.Response(
                200,
                json={
                    "id": oid,
                    "url": f"https://onboarding.sandbox.ztlpay-test.io/flow/{oid}/fresh",
                },
                headers=req_headers,
            )
        if (
            method == "GET"
            and (path == "/onboarding/status" or path.endswith("/status"))
            and path.startswith("/onboarding")
        ):
            return httpx.Response(
                200,
                json={
                    "status": self.onboarding_status,
                    "signingStatus": {
                        "onboardingSigningStatus": (
                            "Completed" if self.onboarding_status == "Accepted" else "InProgress"
                        ),
                        "signers": self.onboarding_signers,
                    },
                },
                headers=req_headers,
            )
        if method == "POST" and path.startswith("/onboarding/") and path.endswith("/cancel"):
            self.onboarding_status = "Rejected"
            return httpx.Response(204, headers=req_headers)
        if method == "POST" and path == "/onboarding/enable-international-payments":
            self.international_status = "InProgress"
            return httpx.Response(
                200,
                json={"url": "https://onboarding.sandbox.ztlpay-test.io/intl/enable"},
                headers=req_headers,
            )
        if method == "GET" and path == "/onboarding/international-payments-enablement/status":
            return httpx.Response(
                200, json={"status": self.international_status}, headers=req_headers
            )

        # Consents
        if method == "POST" and path == "/api/v2/consents":
            self.consent_counter += 1
            cid = f"ztl-consent-{self.consent_counter}"
            sca = (
                {
                    "type": "qr",
                    "qrImage": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk",
                    "qrCode": "bankid://qr",
                    "qrType": "BANKID",
                }
                if (body or {}).get("preferredScaMethod") == "Qr"
                else {
                    "type": "redirect",
                    "url": f"https://auth.sandbox.ztlpay-test.io/consent/{cid}",
                }
            )
            return httpx.Response(
                200,
                json={
                    "id": cid,
                    "status": self.consent_status,
                    "validUntil": (date.today() + timedelta(days=180)).isoformat(),
                    "sca": sca,
                },
                headers=req_headers,
            )
        if method == "GET" and path == "/api/v2/consents":
            cid = headers_lower.get("consent-id", "ztl-consent-1")
            return httpx.Response(
                200,
                json={
                    "id": cid,
                    "status": self.consent_status,
                    "validUntil": (date.today() + timedelta(days=180)).isoformat(),
                },
                headers=req_headers,
            )
        if method == "DELETE" and path == "/api/v2/consents":
            self.consent_status = "REVOKED"
            return httpx.Response(204, headers=req_headers)

        # Accounts / AIS
        if method == "GET" and path == "/api/v2/accounts":
            return httpx.Response(200, json={"accounts": self.accounts}, headers=req_headers)
        if method == "GET" and path.startswith("/api/v2/accounts/") and path.endswith("/balance"):
            acct_id = path.split("/")[4]
            return httpx.Response(
                200,
                json={
                    "id": acct_id,
                    "balance": {
                        "booked": {
                            "amount": self.booked_balance,
                            "currency": self.balance_currency,
                        },
                        "available": {
                            "amount": self.available_balance,
                            "currency": self.balance_currency,
                        },
                    },
                },
                headers=req_headers,
            )
        if (
            method == "GET"
            and path.startswith("/api/v2/accounts/")
            and path.endswith(("/entries/extended", "/entries"))
        ):
            return httpx.Response(200, json={"accountEntries": self.entries}, headers=req_headers)

        # Domestic payments
        if method == "POST" and path == "/api/v2/payments":
            to_acct = ((body or {}).get("to") or {}).get("account") or {}
            cred_acct = str(to_acct.get("bban") or to_acct.get("iban") or "")
            remit_info = (body or {}).get("remittanceInformation") or {}
            if (
                self.reject_ocr_for_account is not None
                and cred_acct == self.reject_ocr_for_account[0]
                and str(remit_info.get("type") or "").lower() == "ocr"
            ):
                return httpx.Response(
                    400,
                    json={
                        "failure": self.reject_ocr_for_account[1],
                        "reason": self.reject_ocr_for_account[2],
                    },
                    headers=req_headers,
                )
            if self.fail_payment_for_account and cred_acct == self.fail_payment_for_account:
                return httpx.Response(
                    422,
                    json=[
                        {
                            "code": "INVALID_ACCOUNT",
                            "path": "creditor.bban",
                            "reason": "Account rejected by bank",
                        }
                    ],
                    headers=req_headers,
                )
            self.payment_counter += 1
            pid = f"ztl-pay-{self.payment_counter}"
            st = {"status": "Unsigned", "statusReason": None}
            self.payment_statuses[pid] = st
            return httpx.Response(
                200,
                json={"paymentId": pid, "paymentStatus": st},
                headers=req_headers,
            )

        # Cross-border / FX payments
        if method == "POST" and path == "/api/v2/payments/cross-border":
            self.payment_counter += 1
            pid = f"ztl-fx-{self.payment_counter}"
            amt = Decimal(str(((body or {}).get("amount") or {}).get("amount") or "100.00"))
            rate = Decimal("11.6500")
            cost = (amt * rate).quantize(Decimal("0.01"))
            expires = (datetime.now(UTC) + timedelta(seconds=self.quote_ttl_seconds)).isoformat()
            st = {"status": "Unsigned", "statusReason": None}
            self.payment_statuses[pid] = st
            return httpx.Response(
                200,
                json={
                    "paymentId": pid,
                    "paymentStatus": st,
                    "costAmount": {"amount": str(cost), "currency": "NOK"},
                    "exchangeRate": str(rate),
                    "quoteExpiryTime": expires,
                },
                headers=req_headers,
            )

        # Payment approve
        if method == "POST" and path == "/api/v2/payments/approve":
            self.approval_counter += 1
            aid = f"ztl-apr-{self.approval_counter}"
            return httpx.Response(
                200,
                json={
                    "id": aid,
                    "status": "AwaitingAuthorization",
                    "sca": {
                        "type": "redirect",
                        "url": f"https://auth.sandbox.ztlpay-test.io/approve/{aid}",
                    },
                },
                headers=req_headers,
            )

        # Payment status
        if method == "GET" and path.startswith("/api/v2/payments/") and path.endswith("/status"):
            pid = path.split("/")[4]
            st = self.payment_statuses.get(pid, {"status": "Scheduled", "statusReason": None})
            return httpx.Response(200, json=st, headers=req_headers)

        # Payment cancel
        if method == "POST" and path == "/api/v2/payments/cancel":
            pid = str((body or {}).get("paymentId") or "")
            if self.cancel_mode == "AUTHORIZATION_REQUIRED":
                return httpx.Response(
                    200,
                    json={
                        "id": f"cancel-{pid}",
                        "cancellationRequestStatus": "AUTHORIZATION_REQUIRED",
                        "currentPaymentStatus": {"status": "Scheduled"},
                        "sca": {
                            "type": "redirect",
                            "url": f"https://auth.sandbox.ztlpay-test.io/cancel/{pid}",
                        },
                    },
                    headers=req_headers,
                )
            st = {"status": "Cancelled", "statusReason": "CancelledByUser"}
            self.payment_statuses[pid] = st
            return httpx.Response(
                200,
                json={
                    "id": f"cancel-{pid}",
                    "cancellationRequestStatus": "ACCEPTED",
                    "currentPaymentStatus": st,
                },
                headers=req_headers,
            )

        # Payroll
        if method == "POST" and path == "/api/v2/payroll":
            self.payroll_counter += 1
            pr_id = f"ztl-payroll-{self.payroll_counter}"
            txs = [
                {
                    "endToEndId": str(
                        (t.get("metadata") or {}).get("endToEndId") or t.get("endToEndId") or ""
                    ),
                    "payrollStatus": "Unsigned",
                    "payrollStatusReason": None,
                }
                for t in ((body or {}).get("transactions") or [])
            ]
            self.payroll_statuses[pr_id] = txs
            return httpx.Response(
                200,
                json={"payrollId": pr_id, "transactions": txs},
                headers=req_headers,
            )
        if method == "POST" and path == "/api/v2/payroll/approve":
            self.approval_counter += 1
            aid = f"ztl-pr-apr-{self.approval_counter}"
            return httpx.Response(
                200,
                json={
                    "id": aid,
                    "status": "AwaitingAuthorization",
                    "sca": {
                        "type": "redirect",
                        "url": f"https://auth.sandbox.ztlpay-test.io/payroll/{aid}",
                    },
                },
                headers=req_headers,
            )
        if method == "GET" and path.startswith("/api/v2/payroll/") and path.endswith("/status"):
            pr_id = path.split("/")[4]
            return httpx.Response(
                200,
                json={"transactions": self.payroll_statuses.get(pr_id, [])},
                headers=req_headers,
            )
        if method == "POST" and path == "/api/v2/payroll/cancel":
            pr_id = str((body or {}).get("payrollId") or "")
            return httpx.Response(
                200,
                json={
                    "id": f"cancel-{pr_id}",
                    "cancellationRequestStatus": "ACCEPTED",
                    "currentPayrollStatus": "Cancelled",
                },
                headers=req_headers,
            )

        return httpx.Response(404, json={"message": f"Unhandled mock route {method} {path}"})


@pytest.fixture
def fake_ztl(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeZtlServer]:
    """Configure sandbox ZTL credentials and wire httpx.MockTransport to ZTL_CLIENT."""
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


def _setup_ready_account(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    *,
    company_id: int,
    headers: dict[str, str] | None = None,
) -> tuple[int, int]:
    """Onboard, grant consent, poll VALID to auto-discover account; return (consent, acct)."""
    req_headers = {"User-Agent": BROWSER_UA, **(headers or {})}

    fake_ztl.onboarding_status = "Accepted"
    ob = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
        headers=req_headers,
    )
    assert ob.status_code == 201, ob.text
    poll_ob = client.get(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding?oppdater=true",
        headers=req_headers,
    )
    assert poll_ob.status_code == 200
    assert poll_ob.json()["status"] == "Accepted"

    fake_ztl.consent_status = "AWAITING_AUTHORIZATION"
    consent = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DNBANOKK",
            "bank_user_id": "TX99999",
            "redirect_uri": "https://myntos.no/betalinger/",
            "valid_days": 180,
        },
        headers=req_headers,
    )
    assert consent.status_code == 201, consent.text
    consent_id = consent.json()["id"]

    fake_ztl.consent_status = "VALID"
    polled = client.get(
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}?oppdater=true",
        headers=req_headers,
    )
    assert polled.status_code == 200, polled.text
    data = polled.json()
    assert data["status"] == "aktiv"
    assert len(data["connected_accounts"]) == 1
    return consent_id, data["connected_accounts"][0]["id"]


def _sign_webhook(
    body_bytes: bytes,
    *,
    secret: str,
    timestamp: int | None = None,
) -> tuple[str, str]:
    ts = str(int(time.time()) if timestamp is None else timestamp)
    sig = hmac.new(
        secret.encode("utf-8"), f"{ts}.".encode() + body_bytes, hashlib.sha256
    ).hexdigest()
    return ts, f"v1={sig}"


# --- 1. OAuth2 caching, 401 retry & paid-plan production gate -------------------


def test_oauth_token_cache_and_single_401_retry(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company, _ = _create_company(client)
    r1 = client.get(f"/api/v1/companies/{company['id']}/betalinger/bankkobling/banker?land=NO")
    assert r1.status_code == 200, r1.text
    assert len(r1.json()) == 2
    assert fake_ztl.token_calls == 1

    # Second call reuses cached OAuth token (and tests 401 refresh retry on another endpoint).
    fake_ztl.fail_first_api_401 = True
    r2 = client.get(
        f"/api/v1/companies/{company['id']}/betalinger/bankkobling/valuta-krav?mottakerland=DE"
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["country_requirements"]["ibanRequired"] is True
    assert fake_ztl.token_calls == 2


def test_paid_plan_gate_production_vs_sandbox(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)

    # Register a plugin policy that blocks free-tier companies.
    async def _free_tier_policy(
        db: Any, company_id: int, *, now: Any = None
    ) -> ext.OpenBankingPlanPolicy:
        return ext.OpenBankingPlanPolicy(
            allowed=False,
            plan_code="free",
            reason="Direkte PSD2-bankkobling i produksjon krever et betalt abonnement.",
        )

    monkeypatch.setattr(ext, "open_banking_plan_policy", _free_tier_policy)

    # In sandbox, paid-plan gate is OFF by default so testing works on any account.
    st_sb = client.get(f"/api/v1/companies/{company['id']}/betalinger/bankkobling")
    assert st_sb.status_code == 200
    assert st_sb.json()["ztl_environment"] == "sandbox"
    assert st_sb.json()["paid_plan_required"] is False
    assert st_sb.json()["plan_allowed"] is True

    # Switch to production: paid-plan gate defaults ON -> 403 open_banking_plan_required!
    monkeypatch.setenv("ZTL_ENVIRONMENT", "production")
    monkeypatch.setenv("ZTL_CLIENT_ID", "prod-client")
    monkeypatch.setenv("ZTL_SECRET", "prod-secret")
    get_settings.cache_clear()

    st_prod = client.get(f"/api/v1/companies/{company['id']}/betalinger/bankkobling")
    assert st_prod.status_code == 200
    assert st_prod.json()["ztl_environment"] == "production"
    assert st_prod.json()["paid_plan_required"] is True
    assert st_prod.json()["plan_allowed"] is False

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "open_banking_plan_required"

    # Paid tier plugin allows production onboarding.
    async def _paid_tier_policy(
        db: Any, company_id: int, *, now: Any = None
    ) -> ext.OpenBankingPlanPolicy:
        return ext.OpenBankingPlanPolicy(allowed=True, plan_code="pro")

    monkeypatch.setattr(ext, "open_banking_plan_policy", _paid_tier_policy)
    allowed = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert allowed.status_code == 201, allowed.text


@pytest.mark.asyncio
async def test_open_banking_plan_policy_highest_priority_plugin_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Higher-priority plugins override lower-priority defaults for Open Banking policy."""

    class _BasePlanPlugin(ext.BaseMyntosPlugin):
        name = "test-base-plan"
        priority = 10

        async def open_banking_plan_policy(
            self, db: Any, company_id: int, *, now: datetime
        ) -> ext.OpenBankingPlanPolicy | None:
            del db, company_id, now
            return ext.OpenBankingPlanPolicy(
                allowed=False,
                plan_code="free",
                reason="Blocked by lower-priority plugin.",
            )

    class _OverridePlanPlugin(ext.BaseMyntosPlugin):
        name = "test-override-plan"
        priority = 50

        async def open_banking_plan_policy(
            self, db: Any, company_id: int, *, now: datetime
        ) -> ext.OpenBankingPlanPolicy | None:
            del db, company_id, now
            return ext.OpenBankingPlanPolicy(
                allowed=False,
                plan_code="trial",
                reason="Overridden by higher-priority plugin.",
            )

    class _PassthroughPlugin(ext.BaseMyntosPlugin):
        name = "test-passthrough-plan"
        priority = 90

        async def open_banking_plan_policy(
            self, db: Any, company_id: int, *, now: datetime
        ) -> ext.OpenBankingPlanPolicy | None:
            del db, company_id, now
            return None

    now = datetime.now(UTC)
    fake_db: Any = object()

    # Plugins are stored sorted ascending by (priority, name); highest priority wins,
    # skipping plugins that return None.
    monkeypatch.setattr(
        ext,
        "loaded_plugins",
        lambda: (_BasePlanPlugin(), _OverridePlanPlugin(), _PassthroughPlugin()),
    )
    policy = await ext.open_banking_plan_policy(fake_db, 1, now=now)
    assert policy.allowed is False
    assert policy.plan_code == "trial"
    assert policy.reason == "Overridden by higher-priority plugin."

    # Without the override, the lower-priority plugin still applies.
    monkeypatch.setattr(
        ext,
        "loaded_plugins",
        lambda: (_BasePlanPlugin(), _PassthroughPlugin()),
    )
    fallback = await ext.open_banking_plan_policy(fake_db, 1, now=now)
    assert fallback.plan_code == "free"
    assert fallback.reason == "Blocked by lower-priority plugin."

    # Standalone core (no plugin returning a policy) defaults to allowed=True.
    monkeypatch.setattr(ext, "loaded_plugins", lambda: (_PassthroughPlugin(),))
    standalone = await ext.open_banking_plan_policy(fake_db, 1, now=now)
    assert standalone.allowed is True
    assert standalone.reason is None


# --- 2. Onboarding (#1-#3) ------------------------------------------------------


def test_onboarding_start_resume_strip_pii_cancel_and_international(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]

    # Test #1: Start onboarding with sandbox orgnr override -> gets fresh URL.
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding",
        json={
            "redirect_url": "https://myntos.no/betalinger/",
            "organization_number_override": "111111111",
        },
    )
    assert r1.status_code == 201, r1.text
    first_url = r1.json()["onboarding_url"]
    assert first_url.startswith("https://onboarding.sandbox.ztlpay-test.io/")

    # Test #2: Resume onboarding calls POST /onboarding again for a fresh URL.
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding",
        json={
            "redirect_url": "https://myntos.no/betalinger/",
            "organization_number_override": "111111111",
        },
    )
    assert r2.status_code == 201
    assert r2.json()["onboarding_url"] != first_url

    # Poll status: signers list NEVER exposes personalNumber.
    polled = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding?oppdater=true")
    assert polled.status_code == 200
    body = polled.json()
    assert len(body["signers"]) == 1
    assert body["signers"][0]["name"] == "Kari Daglig Leder"
    assert "01018012345" not in polled.text
    assert "personalNumber" not in polled.text

    # Test #3: Cancel onboarding -> Rejected -> can start again cleanly.
    cancelled = write(
        client, "POST", f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding/avbryt"
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "Rejected"

    # Simulate 409 COMPANY_ALREADY_EXISTS -> reconciles cleanly to Accepted!
    fake_ztl.onboarding_already_exists = True
    fake_ztl.onboarding_status = "Accepted"
    reconciled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding",
        json={
            "redirect_url": "https://myntos.no/betalinger/",
            "organization_number_override": "111111111",
        },
    )
    assert reconciled.status_code == 201
    assert reconciled.json()["status"] == "Accepted"

    # Enable international payments once Accepted.
    intl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding/utland",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert intl.status_code == 200, intl.text
    assert intl.json()["international_payments_url"].startswith("https://")


# --- 3. Consent & AIS (#4-#8) ---------------------------------------------------


def test_consent_guard_branch_validation_psu_headers_and_revoke(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}

    # Test #4: Attempting payment without consent returns 409 open_banking_consent_required.
    no_consent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "items": [
                {
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "250.00",
                    "due_date": (date.today() + timedelta(days=1)).isoformat(),
                    "message": "Faktura 1",
                }
            ]
        },
        headers=hdr,
    )
    assert no_consent.status_code == 409, no_consent.text
    assert no_consent.json()["code"] == "open_banking_consent_required"

    # Danske Bank requires bank_branch (EBANKING or DISTRICT).
    missing_branch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DABANO22",
            "redirect_uri": "https://myntos.no/betalinger/",
        },
        headers=hdr,
    )
    assert missing_branch.status_code == 422

    # Valid consent with QR SCA forwards truthful PSU headers.
    consent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DABANO22",
            "bank_branch": "DISTRICT",
            "bank_user_id": "TX99999",
            "preferred_sca_method": "Qr",
            "redirect_uri": "https://myntos.no/betalinger/",
        },
        headers=hdr,
    )
    assert consent.status_code == 201, consent.text
    assert consent.json()["sca"]["sca_type"] == "qr"
    consent_call_headers = [
        h
        for (m, p, _), h in zip(fake_ztl.recorded_requests, fake_ztl.recorded_headers, strict=False)
        if m == "POST" and p == "/api/v2/consents"
    ][-1]
    assert consent_call_headers["psu-user-agent"] == BROWSER_UA
    assert "psu-ip-address" in consent_call_headers

    # Revoke consent.
    rev = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent.json()['id']}",
        headers=hdr,
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "tilbakekalt"


def test_ais_balance_and_transaction_sync_deduplication(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # Test #6/#7: Real-time booked and available balances kept distinct.
    bal = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo",
        headers=hdr,
    )
    assert bal.status_code == 200, bal.text
    assert Decimal(bal.json()["booked_balance"]) == Decimal("150000.00")
    assert Decimal(bal.json()["available_balance"]) == Decimal("145000.00")

    # Test #8: Sync booked entries into BankStatementLine; pending skipped; re-sync = 0 dupes.
    fake_ztl.entries = [
        {
            "transactionId": "BK-TX-1001",
            "postedAmount": {"amount": "4500.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-10T08:00:00Z",
            "valueDateTime": f"{YEAR}-03-10T08:00:00Z",
            "remittanceInformation": {"reference": VALID_KID, "unstructured": "Kundebetaling"},
            "debtor": {"name": "Kunde AS"},
        },
        {
            "transactionId": "BK-TX-1002",
            "postedAmount": {"amount": "1250.50", "currency": "NOK"},
            "type": "Debit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-11T09:00:00Z",
            "valueDateTime": f"{YEAR}-03-11T09:00:00Z",
            "remittanceInformation": {"unstructured": "Strømregning"},
            "creditor": {"name": "Kraft AS"},
        },
        {
            "transactionId": "BK-TX-PENDING",
            "postedAmount": {"amount": "999.00", "currency": "NOK"},
            "type": "Debit",
            "status": "Pending",
            "bookingDateTime": f"{YEAR}-03-12T09:00:00Z",
            "creditor": {"name": "Reservert"},
        },
    ]

    sync1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={"from_date": f"{YEAR}-03-01", "to_date": f"{YEAR}-03-31"},
        headers=hdr,
    )
    assert sync1.status_code == 200, sync1.text
    s1 = sync1.json()
    assert s1["lines_new"] == 2
    assert s1["lines_known"] == 0
    assert s1["skipped_unbooked"] == 1

    # Verify lines landed inside standard Bankavstemming endpoint!
    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer?status=alle")
    assert lines.status_code == 200
    assert len(lines.json()) == 2

    # Second sync of overlapping period creates 0 duplicates.
    sync2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={"from_date": f"{YEAR}-03-01", "to_date": f"{YEAR}-03-31"},
        headers=hdr,
    )
    assert sync2.status_code == 200, sync2.text
    assert sync2.json()["lines_new"] == 0
    assert sync2.json()["lines_known"] == 2


def test_ais_sync_refuses_unregistered_company_bank_account(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company, _ = _create_company(client, bank_account=None)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    fake_ztl.entries = [
        {
            "transactionId": "BK-TX-UNREG",
            "postedAmount": {"amount": "100.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": f"{YEAR}-03-10T08:00:00Z",
        }
    ]
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={"from_date": f"{YEAR}-03-01", "to_date": f"{YEAR}-03-31"},
        headers=hdr,
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "unknown_statement_account"


# --- 4. Domestic Payments, Baskets, 4-Eyes, Retry, Cancel & Batch (#9-#23) ------


def test_domestic_single_basket_partial_failure_4eyes_retry_and_cancel(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    # Test #23: Past due date rejected with 422.
    past = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "100.00",
                    "due_date": (date.today() - timedelta(days=1)).isoformat(),
                    "message": "For sent",
                }
            ],
        },
        headers=hdr,
    )
    assert past.status_code == 422

    # Test #19: Exceeding DNB maxBasketSize (3) rejected with 422.
    too_many = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": f"Lev {i}",
                    "creditor_account": CREDITOR_NO,
                    "amount": "10.00",
                    "due_date": tomorrow,
                    "message": f"Faktura {i}",
                }
                for i in range(4)
            ],
        },
        headers=hdr,
    )
    assert too_many.status_code == 422
    assert "kurv" in too_many.json()["detail"].lower() or "3" in too_many.json()["detail"]

    # Test #21: Partial basket failure isolates failed item while persisting valid item.
    fake_ztl.fail_payment_for_account = CREDITOR_NO_2
    partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Gyldig Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "1500.00",
                    "due_date": tomorrow,
                    "kid": VALID_KID,
                },
                {
                    "creditor_name": "Avvist Mottaker AS",
                    "creditor_account": CREDITOR_NO_2,
                    "amount": "500.00",
                    "due_date": tomorrow,
                    "message": "Feiler hos ZTL",
                },
            ],
        },
        headers=hdr,
    )
    fake_ztl.fail_payment_for_account = None
    assert partial.status_code == 201, partial.text
    pb = partial.json()
    assert pb["succeeded_count"] == 1
    assert pb["failed_count"] == 1
    valid_instr = next(i for i in pb["instructions"] if i["status"] == "Unsigned")
    failed_instr = next(i for i in pb["instructions"] if i["status"] == "Failed")
    assert valid_instr["remittance_type"] == "ocr"
    assert failed_instr["error_detail"]

    # Test #13/#14: Start BankID approval -> abort -> retry cleanly with fresh approvalId!
    apr1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [valid_instr["id"]],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=hdr,
    )
    assert apr1.status_code == 200, apr1.text
    apr2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [valid_instr["id"]],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=hdr,
    )
    assert apr2.status_code == 200
    assert apr2.json()["approval_id"] != apr1.json()["approval_id"]

    # Test #12: 4-eyes PartlySigned allows 2nd approver to start approval again.
    ext_pid = valid_instr["external_payment_id"]
    fake_ztl.payment_statuses[ext_pid] = {"status": "PartlySigned", "statusReason": None}
    polled = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}?oppdater=true",
        headers=hdr,
    )
    assert polled.status_code == 200
    assert polled.json()["status"] == "PartlySigned"
    apr3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [valid_instr["id"]],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=hdr,
    )
    assert apr3.status_code == 200

    # Test #20: InsufficientFunds status reason preserved on poll.
    fake_ztl.payment_statuses[ext_pid] = {
        "status": "Failed",
        "statusReason": "InsufficientFunds",
        "statusReasonText": "Ikke dekning på konto",
    }
    insuff = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}?oppdater=true",
        headers=hdr,
    )
    assert insuff.json()["status"] == "Failed"
    assert insuff.json()["status_reason"] == "InsufficientFunds"

    # Test #15 & #16: Cancel ACCEPTED & cancel AUTHORIZATION_REQUIRED SCA.
    fake_ztl.payment_statuses[ext_pid] = {"status": "Scheduled", "statusReason": None}
    client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}?oppdater=true",
        headers=hdr,
    )
    fake_ztl.cancel_mode = "AUTHORIZATION_REQUIRED"
    c_sca = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}/avbryt",
        json={"callback_url": "https://myntos.no/betalinger/"},
        headers=hdr,
    )
    assert c_sca.status_code == 200
    assert c_sca.json()["cancellation_request_status"] == "AUTHORIZATION_REQUIRED"
    assert c_sca.json()["sca"]["url"].startswith("https://")

    fake_ztl.cancel_mode = "ACCEPTED"
    c_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}/avbryt",
        json={"callback_url": "https://myntos.no/betalinger/"},
        headers=hdr,
    )
    assert c_ok.status_code == 200
    assert c_ok.json()["instruction"]["status"] == "Cancelled"


def test_initiate_psd2_payments_from_approved_payment_batch(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    ba_id = company["bank_accounts"][0]["id"]
    batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": ba_id,
            "execution_date": tomorrow,
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "manuell",
                    "creditor_name": "Skatteetaten",
                    "creditor_account": "76940524802",
                    "amount": "4200.00",
                    "kid": VALID_KID,
                }
            ],
        },
    )
    assert batch.status_code == 201, batch.text
    batch_id = batch.json()["id"]

    # Draft batch cannot be sent yet.
    not_approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "payment_batch_id": batch_id},
        headers=hdr,
    )
    assert not_approved.status_code == 409

    # Approve batch -> send via PSD2 succeeds and links payment_batch_id.
    app = write(
        client, "POST", f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn"
    )
    assert app.status_code == 200
    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "payment_batch_id": batch_id},
        headers=hdr,
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["succeeded_count"] == 1
    assert sent.json()["instructions"][0]["payment_batch_id"] == batch_id


# --- 5. Payroll (#24-#28) -------------------------------------------------------


def test_payroll_cutoff_international_split_separate_sca_and_balance_warning(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # Set Oslo time to Wednesday 10:15 (before 11:00 cutoff).
    wed_morning = datetime(2026, 6, 10, 10, 15, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed_morning)

    # Test #27 + #28: 2 NO NOK + 1 DE EUR -> auto split into 2 SCAs + balance warning!
    fake_ztl.available_balance = "50000.00"
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
        json={
            "connected_account_id": acct_id,
            "due_date": "2026-06-10",
            "recipients": [
                {"name": "Ola Nordmann", "account": CREDITOR_NO, "amount": "35000.00"},
                {"name": "Kari Nordmann", "account": CREDITOR_NO_2, "amount": "30000.00"},
                {
                    "name": "Hans Ausland",
                    "account": CREDITOR_DE_IBAN,
                    "amount": "2500.00",
                    "currency": "EUR",
                    "country": "DE",
                    "bic": "COBADEFFXXX",
                },
            ],
        },
        headers=hdr,
    )
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["payroll_instruction"] is not None
    assert data["payroll_instruction"]["kind"] == "payroll"
    assert len(data["international_instructions"]) == 1
    assert data["international_instructions"][0]["kind"] == "cross_border"
    assert data["requires_separate_sca"] is True
    assert "15:30" in (data["timing_note"] or "")
    assert any("disponibel saldo" in w.lower() for w in data["warnings"])

    # Cannot approve payroll and cross_border together in one BankID SCA!
    mixed_approve = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [
                data["payroll_instruction"]["id"],
                data["international_instructions"][0]["id"],
            ],
            "callback_url": "https://myntos.no/betalinger/",
            "fx_terms_accepted": True,
        },
        headers=hdr,
    )
    assert mixed_approve.status_code == 422

    # Test #25: Same-day salary AFTER 11:00 Oslo is refused (422).
    wed_afternoon = datetime(2026, 6, 10, 11, 30, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed_afternoon)
    after_cutoff = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
        json={
            "connected_account_id": acct_id,
            "due_date": "2026-06-10",
            "recipients": [{"name": "Ola", "account": CREDITOR_NO, "amount": "10000.00"}],
        },
        headers=hdr,
    )
    assert after_cutoff.status_code == 422
    assert "11:00" in after_cutoff.json()["detail"]

    # Test #26: Next-day salary succeeds with 09:30-10:00 timing note.
    next_day = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
        json={
            "connected_account_id": acct_id,
            "due_date": "2026-06-11",
            "recipients": [{"name": "Ola", "account": CREDITOR_NO, "amount": "10000.00"}],
        },
        headers=hdr,
    )
    assert next_day.status_code == 201
    assert "09:30" in (next_day.json()["timing_note"] or "")
    pr_instr = next_day.json()["payroll_instruction"]
    assert pr_instr["creditor_name"] == "Ola"

    # Polling payroll status must persist updated per-item statuses in payroll_transactions_json.
    ext_pr_id = pr_instr["external_payment_id"]
    for item in fake_ztl.payroll_statuses[ext_pr_id]:
        item["payrollStatus"] = "InProgress"
    polled = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{pr_instr['id']}?oppdater=true",
        headers=hdr,
    )
    assert polled.status_code == 200
    assert polled.json()["status"] == "InProgress"
    assert polled.json()["payroll_transactions"][0]["status"] == "InProgress"

    # Re-reading from DB without polling verifies SQLAlchemy flushed the JSON mutation.
    persisted = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{pr_instr['id']}",
        headers=hdr,
    )
    assert persisted.status_code == 200
    assert persisted.json()["payroll_transactions"][0]["status"] == "InProgress"


# --- 6. International / FX Payments (#29-#35) -----------------------------------


def test_fx_binding_terms_quote_expiry_refresh_fwd_cancel_and_weekend_rules(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # Test #34: Weekend closure (Saturday 14:00 Oslo) blocks international FX with 422.
    sat_oslo = datetime(2026, 6, 13, 14, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: sat_oslo)
    weekend = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Berlin GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "currency": "EUR",
                    "amount": "1000.00",
                    "due_date": "2026-06-15",
                    "message": "INV-900",
                }
            ],
        },
        headers=hdr,
    )
    assert weekend.status_code == 422
    assert "helg" in weekend.json()["detail"].lower()

    # Test #33 + #35 + #31: Fri 17:00 Oslo -> Friday notice + balance warning + mixed basket!
    fri_evening = datetime(2026, 6, 12, 17, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: fri_evening)
    fake_ztl.available_balance = "5000.00"
    fake_ztl.quote_ttl_seconds = -10  # already expired to test #30!

    mixed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "SPOT GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "currency": "EUR",
                    "amount": "1000.00",
                    "due_date": "2026-06-12",
                    "message": "SPOT",
                },
                {
                    "creditor_name": "FWD GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "currency": "EUR",
                    "amount": "500.00",
                    "due_date": "2026-06-25",
                    "message": "FWD",
                },
                {
                    "creditor_name": "Norsk Lev AS",
                    "creditor_account": CREDITOR_NO,
                    "creditor_country": "NO",
                    "currency": "NOK",
                    "amount": "200.00",
                    "due_date": "2026-06-15",
                    "message": "DOM",
                },
            ],
        },
        headers=hdr,
    )
    assert mixed.status_code == 201, mixed.text
    mb = mixed.json()
    assert mb["succeeded_count"] == 3
    assert any("fredag" in w.lower() for w in mb["warnings"])
    assert any("disponibel saldo" in w.lower() for w in mb["warnings"])
    spot_row = next(i for i in mb["instructions"] if i["creditor_name"] == "SPOT GmbH")
    fwd_row = next(i for i in mb["instructions"] if i["creditor_name"] == "FWD GmbH")
    assert spot_row["is_forward"] is False
    assert fwd_row["is_forward"] is True

    # Test #30: Expired quote rejected with 409 -> refresh quote -> test #29 terms -> approve!
    expired = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [spot_row["id"]],
            "callback_url": "https://myntos.no/betalinger/",
            "fx_terms_accepted": True,
        },
        headers=hdr,
    )
    assert expired.status_code == 409

    fake_ztl.quote_ttl_seconds = 180
    refreshed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{spot_row['id']}/oppdater-kurs",
        headers=hdr,
    )
    assert refreshed.status_code == 201, refreshed.text
    new_spot_id = refreshed.json()["id"]
    assert new_spot_id != spot_row["id"]

    # Test #29: Binding FX terms required before approval (422 if fx_terms_accepted=False).
    no_terms = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [new_spot_id],
            "callback_url": "https://myntos.no/betalinger/",
            "fx_terms_accepted": False,
        },
        headers=hdr,
    )
    assert no_terms.status_code == 422

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [new_spot_id],
            "callback_url": "https://myntos.no/betalinger/",
            "fx_terms_accepted": True,
        },
        headers=hdr,
    )
    assert approved.status_code == 200, approved.text

    # Test #32: Cancelling an initiated FWD requires confirm_fx_cancellation_fee=True (409 guard).
    fake_ztl.payment_statuses[fwd_row["external_payment_id"]] = {
        "status": "Scheduled",
        "statusReason": None,
    }
    client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{fwd_row['id']}?oppdater=true",
        headers=hdr,
    )
    fwd_no_fee = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{fwd_row['id']}/avbryt",
        json={
            "callback_url": "https://myntos.no/betalinger/",
            "confirm_fx_cancellation_fee": False,
        },
        headers=hdr,
    )
    assert fwd_no_fee.status_code == 409

    fwd_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{fwd_row['id']}/avbryt",
        json={
            "callback_url": "https://myntos.no/betalinger/",
            "confirm_fx_cancellation_fee": True,
        },
        headers=hdr,
    )
    assert fwd_ok.status_code == 200
    assert fwd_ok.json()["instruction"]["status"] == "Cancelled"


# --- 7. Signed Inbound Webhook Verification & Event Ordering --------------------


def test_ztl_webhook_security_idempotency_and_out_of_order(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    # Create one payment so webhook can update it.
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Webhook Lev AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "750.00",
                    "due_date": tomorrow,
                    "message": "WH-1",
                }
            ],
        },
        headers=hdr,
    )
    instr = pay.json()["instructions"][0]
    ext_pid = instr["external_payment_id"]

    # Unconfigured webhook returns 503.
    monkeypatch.delenv("ZTL_WEBHOOK_SIGNING_SECRET", raising=False)
    get_settings.cache_clear()
    unconf = client.post("/api/v1/webhooks/ztl", content=b"{}")
    assert unconf.status_code == 503

    # Configure raw UTF-8 signing secret + bearer token.
    wh_secret = "ztl_whsec_raw_utf8_secret_not_base64!"
    wh_bearer = "myntos-webhook-bearer-token"
    monkeypatch.setenv("ZTL_WEBHOOK_SIGNING_SECRET", wh_secret)
    monkeypatch.setenv("ZTL_WEBHOOK_BEARER_TOKEN", wh_bearer)
    get_settings.cache_clear()

    # Bad signature -> 401.
    body_test = json.dumps({"id": "evt-test-1", "type": "webhook.test"}).encode()
    ts_ok, sig_ok = _sign_webhook(body_test, secret=wh_secret)
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=body_test,
            headers={
                "X-ZTL-Webhook-Timestamp": ts_ok,
                "X-ZTL-Webhook-Signature": "v1=deadbeef",
                "Authorization": f"Bearer {wh_bearer}",
            },
        ).status_code
        == 401
    )

    # Stale timestamp (>5 min) -> 401.
    ts_old, sig_old = _sign_webhook(body_test, secret=wh_secret, timestamp=int(time.time()) - 900)
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=body_test,
            headers={
                "X-ZTL-Webhook-Timestamp": ts_old,
                "X-ZTL-Webhook-Signature": sig_old,
                "Authorization": f"Bearer {wh_bearer}",
            },
        ).status_code
        == 401
    )

    # Wrong bearer -> 401.
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=body_test,
            headers={
                "X-ZTL-Webhook-Timestamp": ts_ok,
                "X-ZTL-Webhook-Signature": sig_ok,
                "Authorization": "Bearer wrong-token",
            },
        ).status_code
        == 401
    )

    # Valid webhook.test -> 200.
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=body_test,
            headers={
                "X-ZTL-Webhook-Timestamp": ts_ok,
                "X-ZTL-Webhook-Signature": sig_ok,
                "Authorization": f"Bearer {wh_bearer}",
                "X-ZTL-Webhook-Event": "webhook.test",
            },
        ).status_code
        == 200
    )

    # Valid PAYMENT_STATUS_COMPLETED updates instruction -> Completed.
    now_utc = datetime.now(UTC)
    ev_complete = json.dumps(
        {
            "id": "evt-pay-2",
            "type": "PAYMENT_STATUS_COMPLETED",
            "occurredAt": (now_utc + timedelta(minutes=5)).isoformat(),
            "data": {"paymentId": ext_pid, "status": "Completed"},
        }
    ).encode()
    ts2, sig2 = _sign_webhook(ev_complete, secret=wh_secret)
    r_ok = client.post(
        "/api/v1/webhooks/ztl",
        content=ev_complete,
        headers={
            "X-ZTL-Webhook-Timestamp": ts2,
            "X-ZTL-Webhook-Signature": sig2,
            "Authorization": f"Bearer {wh_bearer}",
        },
    )
    assert r_ok.status_code == 200

    # Duplicate event_id -> 200 idempotent no-op.
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=ev_complete,
            headers={
                "X-ZTL-Webhook-Timestamp": ts2,
                "X-ZTL-Webhook-Signature": sig2,
                "Authorization": f"Bearer {wh_bearer}",
            },
        ).status_code
        == 200
    )

    # Older out-of-order occurredAt (+1 min < +5 min) MUST NOT downgrade Completed -> Scheduled!
    ev_older = json.dumps(
        {
            "id": "evt-pay-1-late",
            "type": "PAYMENT_STATUS_SCHEDULED",
            "occurredAt": (now_utc + timedelta(minutes=1)).isoformat(),
            "data": {"paymentId": ext_pid, "status": "Scheduled"},
        }
    ).encode()
    ts3, sig3 = _sign_webhook(ev_older, secret=wh_secret)
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=ev_older,
            headers={
                "X-ZTL-Webhook-Timestamp": ts3,
                "X-ZTL-Webhook-Signature": sig3,
                "Authorization": f"Bearer {wh_bearer}",
            },
        ).status_code
        == 200
    )

    stored = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr['id']}?oppdater=false"
    )
    assert stored.status_code == 200
    assert stored.json()["status"] == "Completed"


# --- 8. Human-Only Agent Gate & Cross-Company Isolation -------------------------


def test_agent_keys_refused_on_human_only_psd2_mutations_and_isolated_cross_company(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    company_a, sess_a = _create_company(client, orgnr=ORGNR_A, name="Selskap A AS")
    cid_a = company_a["id"]
    consent_a, acct_a = _setup_ready_account(client, fake_ztl, company_id=cid_a)

    # Create full-scope agent key on company A with direct PSD2 access enabled.
    agent_hdr = {
        **agent_header(client, cid_a, scopes=("read", "write", "post"), psd2_read_allowed=True),
        "User-Agent": BROWSER_UA,
    }

    # Agent CAN read banks and connected accounts.
    assert (
        client.get(
            f"/api/v1/companies/{cid_a}/betalinger/bankkobling/banker?land=NO",
            headers=agent_hdr,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid_a}/betalinger/bankkobling/kontoer",
            headers=agent_hdr,
        ).status_code
        == 200
    )

    # Agent MUST BE REFUSED (403 not_for_agent_keys) on onboarding, revoke, initiate/approve/cancel!
    human_only_calls: list[Callable[[], httpx.Response]] = [
        lambda: client.post(
            f"/api/v1/companies/{cid_a}/betalinger/bankkobling/onboarding",
            json={"redirect_url": "https://myntos.no/betalinger/"},
            headers=agent_hdr,
        ),
        lambda: client.delete(
            f"/api/v1/companies/{cid_a}/betalinger/bankkobling/samtykke/{consent_a}",
            headers=agent_hdr,
        ),
        lambda: client.post(
            f"/api/v1/companies/{cid_a}/betalinger/bankkobling/betalinger",
            json={"connected_account_id": acct_a, "items": []},
            headers=agent_hdr,
        ),
        lambda: client.post(
            f"/api/v1/companies/{cid_a}/betalinger/bankkobling/lonn",
            json={
                "connected_account_id": acct_a,
                "due_date": (date.today() + timedelta(days=1)).isoformat(),
                "recipients": [{"name": "Ola", "account": CREDITOR_NO, "amount": "100.00"}],
            },
            headers=agent_hdr,
        ),
        lambda: client.post(
            f"/api/v1/companies/{cid_a}/betalinger/bankkobling/betalinger/godkjenn",
            json={"instruction_ids": [1], "callback_url": "https://myntos.no/betalinger/"},
            headers=agent_hdr,
        ),
    ]
    for call in human_only_calls:
        resp = call()
        assert resp.status_code == 403, resp.text
        assert resp.json()["code"] == "not_for_agent_keys"

    # Cross-company isolation: company B (in same org) gets 404 on company A's consent/account.
    company_b, _ = _create_company(
        client, orgnr=ORGNR_B, name="Selskap B AS", bank_account=CREDITOR_NO_2, session=sess_a
    )
    cid_b = company_b["id"]
    assert (
        client.get(
            f"/api/v1/companies/{cid_b}/betalinger/bankkobling/samtykke/{consent_a}?oppdater=false"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid_b}/betalinger/bankkobling/kontoer/{acct_a}/saldo"
        ).status_code
        == 404
    )


def test_ztl_cross_tenant_orgnr_isolation_and_cancel_protection(
    client: TestClient, fake_ztl: FakeZtlServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C-1: A second tenant entering the same org.nr. cannot cancel, onboard, or hijack ZTL."""
    from myntos.core import config as cfg_mod

    # Victim company A starts ZTL onboarding cleanly.
    company_a, _ = _create_company(client, orgnr=ORGNR_A, name="Offer Selskap AS")
    cid_a = company_a["id"]
    started = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert started.status_code == 201, started.text
    calls_before_attack = len(fake_ztl.recorded_requests)

    # Attacker registers a separate user/org and creates a company with the same org.nr.
    write(client, "POST", "/api/v1/auth/logout")
    attacker_sess = register(client, email="attacker-ztl@example.no", full_name="Attacker")
    company_b, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Attacker Clone AS",
        bank_account=CREDITOR_NO_2,
        session=attacker_sess,
    )
    cid_b = company_b["id"]

    # 1. Attacker cannot start onboarding for an orgnr already claimed by Victim A.
    hijack_ob = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/onboarding",
        json={"redirect_url": "https://myntos.no/betalinger/"},
    )
    assert hijack_ob.status_code == 409, hijack_ob.text
    assert hijack_ob.json()["code"] == "open_banking_conflict"

    # 2. Attacker cannot create a ZTL consent for an orgnr claimed by Victim A.
    hijack_consent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bic": "DNBANOKK",
            "bank_user_id": "TX99999",
            "redirect_uri": "https://myntos.no/betalinger/",
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert hijack_consent.status_code == 409, hijack_consent.text
    assert hijack_consent.json()["code"] == "open_banking_conflict"

    # 3. Attacker cannot cancel Victim A's ZTL subscription via abonnement/avslutt
    #    (no own onboarding -> local no-op with remote_cancelled=False, zero ZTL call, no oracle).
    hijack_cancel = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/abonnement/avslutt",
        json={},
    )
    assert hijack_cancel.status_code == 200, hijack_cancel.text
    assert hijack_cancel.json()["remote_cancelled"] is False
    assert hijack_cancel.json()["onboardings_updated"] == 0
    # No mutating or tenant-scoped ZTL call was made by any of the three attacks.
    assert not any(
        m in ("POST", "PUT", "DELETE")
        for m, _, _ in fake_ztl.recorded_requests[calls_before_attack:]
    )

    # 4. Even on an unclaimed orgnr, calling abonnement/avslutt with zero onboardings
    #    must NEVER call ZTL cancel upstream.
    company_c, _ = _create_company(
        client,
        orgnr=ORGNR_B,
        name="No Onboarding AS",
        bank_account=CREDITOR_NO_2,
        session=attacker_sess,
    )
    cid_c = company_c["id"]
    empty_cancel = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_c}/betalinger/bankkobling/abonnement/avslutt",
        json={},
    )
    assert empty_cancel.status_code == 200, empty_cancel.text
    assert empty_cancel.json()["remote_cancelled"] is False
    assert not any(
        m == "DELETE" and "/subscriptions" in p
        for m, p, _ in fake_ztl.recorded_requests[calls_before_attack:]
    )

    # 5. In production mode, an unverified company hitting 409 COMPANY_ALREADY_EXISTS
    #    for an unknown pre-existing ZTL onboarding must be refused (never adopt or leak signers).
    monkeypatch.setenv("ZTL_ENVIRONMENT", "production")
    monkeypatch.setenv("ZTL_CLIENT_ID", "prod-client")
    monkeypatch.setenv("ZTL_SECRET", "prod-secret")
    cfg_mod.get_settings.cache_clear()
    try:
        fake_ztl.onboarding_already_exists = True
        fake_ztl.onboarding_status = "WaitingForSigners"
        unverified_adopt = write(
            client,
            "POST",
            f"/api/v1/companies/{cid_c}/betalinger/bankkobling/onboarding",
            json={"redirect_url": "https://myntos.no/betalinger/"},
        )
        assert unverified_adopt.status_code == 409, unverified_adopt.text
        assert unverified_adopt.json()["code"] == "open_banking_conflict"
        assert "Altinn" in unverified_adopt.text
        assert "Kari Daglig Leder" not in unverified_adopt.text
    finally:
        monkeypatch.delenv("ZTL_ENVIRONMENT", raising=False)
        monkeypatch.delenv("ZTL_CLIENT_ID", raising=False)
        monkeypatch.delenv("ZTL_SECRET", raising=False)
        cfg_mod.get_settings.cache_clear()
