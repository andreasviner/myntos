"""Shared offline ZTL Payment V2 mock server and test fixtures/helpers."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.integrations import ztl
from tests.conftest import register, write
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
    address_line: str | None = "Karl Johans gate 22",
    postal_code: str | None = "0159",
    city: str | None = "Oslo",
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
    if address_line is not None:
        body["address_line"] = address_line
    if postal_code is not None:
        body["postal_code"] = postal_code
    if city is not None:
        body["city"] = city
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
    poll_ob = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/onboarding/oppdater",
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
    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke/{consent_id}/oppdater",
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
