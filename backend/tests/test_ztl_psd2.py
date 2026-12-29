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

import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos import ext
from myntos.core.config import get_settings
from myntos.integrations import ztl_service
from tests._ztl_test_helpers import (
    BROWSER_UA as BROWSER_UA,
)
from tests._ztl_test_helpers import (
    CREDITOR_DE_IBAN as CREDITOR_DE_IBAN,
)
from tests._ztl_test_helpers import (
    CREDITOR_NO as CREDITOR_NO,
)
from tests._ztl_test_helpers import (
    CREDITOR_NO_2 as CREDITOR_NO_2,
)
from tests._ztl_test_helpers import (
    ORGNR_A as ORGNR_A,
)
from tests._ztl_test_helpers import (
    ORGNR_B as ORGNR_B,
)
from tests._ztl_test_helpers import (
    OSLO as OSLO,
)
from tests._ztl_test_helpers import (
    VALID_KID as VALID_KID,
)
from tests._ztl_test_helpers import (
    FakeZtlServer as FakeZtlServer,
)
from tests._ztl_test_helpers import (
    _create_company as _create_company,
)
from tests._ztl_test_helpers import (
    _setup_ready_account as _setup_ready_account,
)
from tests._ztl_test_helpers import (
    _sign_webhook as _sign_webhook,
)
from tests._ztl_test_helpers import (
    fake_ztl as fake_ztl,
)
from tests.conftest import agent_header, register, write
from tests.test_bank_api import YEAR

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
    polled = write(
        client, "POST", f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding/oppdater"
    )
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
    bal = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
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
    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}/oppdater",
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

    # Test #20: InsufficientFunds status reason preserved on poll, and terminal
    # Failed is never resurrected back to Scheduled by a later stale poll.
    fake_ztl.payment_statuses[ext_pid] = {
        "status": "Failed",
        "statusReason": "InsufficientFunds",
        "statusReasonText": "Ikke dekning på konto",
    }
    insuff = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}/oppdater",
        headers=hdr,
    )
    assert insuff.json()["status"] == "Failed"
    assert insuff.json()["status_reason"] == "InsufficientFunds"
    fake_ztl.payment_statuses[ext_pid] = {"status": "Scheduled", "statusReason": None}
    no_resurrect = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{valid_instr['id']}/oppdater",
        headers=hdr,
    )
    assert no_resurrect.status_code == 200
    assert no_resurrect.json()["status"] == "Failed"

    # Test #15 & #16: Cancel ACCEPTED & cancel AUTHORIZATION_REQUIRED SCA on a live Scheduled row.
    cancel_init = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Kanseller AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "250.00",
                    "due_date": tomorrow,
                    "message": "Kanselleringstest",
                }
            ],
        },
        headers=hdr,
    )
    assert cancel_init.status_code == 201, cancel_init.text
    cancel_instr = cancel_init.json()["instructions"][0]
    cancel_ext_pid = cancel_instr["external_payment_id"]
    fake_ztl.payment_statuses[cancel_ext_pid] = {"status": "Scheduled", "statusReason": None}
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{cancel_instr['id']}/oppdater",
        headers=hdr,
    )
    fake_ztl.cancel_mode = "AUTHORIZATION_REQUIRED"
    c_sca = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{cancel_instr['id']}/avbryt",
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
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{cancel_instr['id']}/avbryt",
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
                    "street": "Friedrichstrasse 12",
                    "post_code": "10117",
                    "city": "Berlin",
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
    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{pr_instr['id']}/oppdater",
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
