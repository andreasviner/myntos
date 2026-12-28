"""Comprehensive tests for PSD2 pay-per-payment fee consent, ledger, and paid-tier gating.

Covers:
- Strict paid-tier gating across live ZTL operations (`403 open_banking_plan_required`)
  while keeping read-only status/overview/fee endpoints and cancel/revoke flows open.
- Mandatory explicit human billing consent (`403 open_banking_fee_agreement_required`)
  across all outgoing payment, workflow, approval, and FX-refresh routes, with EN translation.
- Strictly human-only `POST .../gebyravtale` (`403 not_for_agent_keys`), `billing:manage`
  role check, version validation, cross-company isolation, revoke re-blocking, and GDPR
  user erasure nullifying `accepted_by_user_id`.
- Idempotent per-transaction fee recording on `Completed` (2.50 kr domestic, 5.00 kr per
  completed domestic payroll transaction, 0.00 kr international) via both signed inbound
  webhooks and status polling, never charging non-completed/cancelled/rejected payments
  and never double-billing on retries.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.bank.payment_models import (
    BankPaymentFeeAgreement,
    BankPaymentFeeEntry,
    BankPaymentInstruction,
)
from myntos.integrations import ztl_service
from tests.conftest import PASSWORD, agent_header, join_company, write
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_DE_IBAN,
    CREDITOR_NO,
    CREDITOR_NO_2,
    ORGNR_A,
    ORGNR_B,
    VALID_KID,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
    fake_ztl,  # noqa: F401 - pytest fixture import
)


def _signed_webhook_headers(
    secret: str, raw_body: bytes, event_type: str, delivery_id: str
) -> dict[str, str]:
    ts = str(int(time.time()))
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{ts}.".encode() + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-ZTL-Webhook-Timestamp": ts,
        "X-ZTL-Webhook-Signature": f"v1={sig}",
        "X-ZTL-Webhook-Event": event_type,
        "X-ZTL-Webhook-Id": delivery_id,
    }


def _set_plan_policy(
    monkeypatch: pytest.MonkeyPatch,
    *,
    allowed: bool,
    plan_code: str | None = None,
    reason: str | None = None,
) -> None:
    async def _policy(db: Any, company_id: int, *, now: Any = None) -> ext.OpenBankingPlanPolicy:
        return ext.OpenBankingPlanPolicy(
            allowed=allowed,
            plan_code=plan_code,
            plan_label=plan_code,
            reason=reason,
        )

    monkeypatch.setattr(ext, "open_banking_plan_policy", _policy)


def _accept_fee_agreement(
    client: TestClient,
    company_id: int,
    *,
    billing_email: str | None = "faktura@psd2test.no",
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/gebyravtale",
        json={
            "accepted": True,
            "terms_version": ztl_service.PSD2_FEE_TERMS_VERSION,
            "billing_email": billing_email,
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert resp.status_code == 200, resp.text
    return cast(dict[str, Any], resp.json())


def test_strict_paid_tier_gating_on_all_live_ztl_endpoints(
    client: TestClient,
    fake_ztl: FakeZtlServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    headers = {"User-Agent": BROWSER_UA}

    # First set up an onboarding, consent, and connected account in sandbox so we have real IDs.
    consent_id, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # Now enforce paid-plan requirement with a blocked (free/trial) policy.
    monkeypatch.setenv("ZTL_REQUIRE_PAID_PLAN", "true")
    get_settings.cache_clear()
    _set_plan_policy(
        monkeypatch,
        allowed=False,
        plan_code="start",
        reason=(
            "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement og er ikke "
            "inkludert i gratis prøveperiode."
        ),
    )

    # Read-only status, overview, and fee schedule stay accessible.
    st = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling")
    assert st.status_code == 200
    assert st.json()["plan_allowed"] is False
    assert st.json()["paid_plan_required"] is True

    ov = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt")
    assert ov.status_code == 200

    fee_r = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyr")
    assert fee_r.status_code == 200

    # Every live ZTL operation must reject with 403 open_banking_plan_required.
    blocked_calls = [
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}/autosynk",
            json={"auto_sync_enabled": False},
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}/oppdater",
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/oppdater",
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/registrer-bankkonto",
            json={},
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
            headers=headers,
        ),
        client.get(
            f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/transaksjoner/tx-1/detaljer",
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/valuta/valider",
            json={
                "connected_account_id": acct_id,
                "item": {
                    "creditor_name": "GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "amount": "100.00",
                    "currency": "EUR",
                    "due_date": (date.today() + timedelta(days=3)).isoformat(),
                    "message": "Inv 1",
                },
            },
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyravtale",
            json={"accepted": True, "terms_version": ztl_service.PSD2_FEE_TERMS_VERSION},
            headers=headers,
        ),
    ]
    for resp in blocked_calls:
        assert resp.status_code == 403, f"{resp.request.method} {resp.request.url}: {resp.text}"
        assert resp.json()["code"] == "open_banking_plan_required", resp.text

    # Revoking fee agreement and revoking consent remain allowed even after downgrading to free!
    rev_fee = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyravtale",
        json={"accepted": False},
        headers=headers,
    )
    assert rev_fee.status_code == 200, rev_fee.text

    rev_consent = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}",
        headers=headers,
    )
    assert rev_consent.status_code == 200, rev_consent.text

    # Upgrading to an active paid plan immediately unlocks live operations.
    _set_plan_policy(monkeypatch, allowed=True, plan_code="pro")
    acc = _accept_fee_agreement(client, cid)
    assert acc["accepted"] is True


def test_fee_agreement_required_across_outgoing_payments_approval_and_en_translation(
    client: TestClient,
    fake_ztl: FakeZtlServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    headers = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # Create an unsigned domestic instruction while fee agreement is OFF to test approval gate.
    due_iso = (date.today() + timedelta(days=2)).isoformat()
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Norsk Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "500.00",
                    "due_date": due_iso,
                    "kid": VALID_KID,
                }
            ],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    instr_id = created.json()["instructions"][0]["id"]

    # Now require fee agreement (production behaviour) with active paid plan.
    monkeypatch.setenv("ZTL_REQUIRE_PAID_PLAN", "true")
    monkeypatch.setenv("ZTL_REQUIRE_FEE_AGREEMENT", "true")
    get_settings.cache_clear()
    _set_plan_policy(monkeypatch, allowed=True, plan_code="pro")

    status_resp = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling")
    assert status_resp.status_code == 200
    assert status_resp.json()["fee_agreement_required"] is True
    assert status_resp.json()["fee_agreement_accepted"] is False

    # Every outgoing payment/approval route refuses with 403 open_banking_fee_agreement_required.
    blocked_routes = [
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
            json={
                "connected_account_id": acct_id,
                "items": [
                    {
                        "creditor_name": "Norsk Leverandør AS",
                        "creditor_account": CREDITOR_NO,
                        "amount": "500.00",
                        "due_date": due_iso,
                        "kid": VALID_KID,
                    }
                ],
            },
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
            json={
                "connected_account_id": acct_id,
                "due_date": due_iso,
                "recipients": [
                    {
                        "name": "Ola Ansatt",
                        "account": CREDITOR_NO,
                        "amount": "25000.00",
                    }
                ],
            },
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
            json={"supplier_invoice_ids": [999999], "connected_account_id": acct_id},
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/999999",
            json={"connected_account_id": acct_id},
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/999999",
            json={"connected_account_id": acct_id},
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/skattekrav",
            json={
                "connected_account_id": acct_id,
                "creditor_account": "76940524802",
                "amount": "1200.00",
                "due_date": due_iso,
                "kid": VALID_KID,
                "purpose_code": "TAXS",
            },
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
            json={
                "instruction_ids": [instr_id],
                "callback_url": "https://myntos.no/betalinger/",
            },
            headers=headers,
        ),
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/oppdater-kurs",
            headers=headers,
        ),
    ]
    for resp in blocked_routes:
        assert resp.status_code == 403, f"{resp.request.url}: {resp.text}"
        body = resp.json()
        assert body["code"] == "open_banking_fee_agreement_required", body
        assert "2,50 kr" in body["detail"]
        assert "5,00 kr" in body["detail"]
        assert "0 kr" in body["detail"]
        assert "100 kr" in body["detail"]

    # Check Accept-Language: en translation.
    en_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [instr_id],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers={**headers, "Accept-Language": "en"},
    )
    assert en_resp.status_code == 403
    assert en_resp.json()["code"] == "open_banking_fee_agreement_required"
    assert "domestic" in en_resp.json()["detail"].lower()
    assert "salary transaction" in en_resp.json()["detail"].lower()

    # Accept the agreement -> payment initiation and approval now succeed!
    accepted = _accept_fee_agreement(client, cid)
    assert accepted["accepted"] is True
    assert accepted["accepted_terms_version"] == ztl_service.PSD2_FEE_TERMS_VERSION
    assert accepted["domestic_fee_nok"] == "2.50"
    assert accepted["payroll_fee_nok"] == "5.00"
    assert accepted["international_fee_nok"] == "0.00"
    assert accepted["billing_threshold_nok"] == "100.00"

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [instr_id],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=headers,
    )
    assert approved.status_code == 200, approved.text

    # Revoke agreement -> immediately re-blocks outgoing payments!
    revoked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyravtale",
        json={"accepted": False},
        headers=headers,
    )
    assert revoked.status_code == 200
    assert revoked.json()["accepted"] is False

    reblocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [instr_id],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=headers,
    )
    assert reblocked.status_code == 403
    assert reblocked.json()["code"] == "open_banking_fee_agreement_required"


def test_fee_agreement_human_only_role_isolation_version_and_erasure(
    client: TestClient,
    fake_ztl: FakeZtlServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_a, sess_a = _create_company(client, orgnr=ORGNR_A, name="Company A AS")
    company_b, _ = _create_company(client, orgnr=ORGNR_B, name="Company B AS", session=sess_a)
    cid_a = company_a["id"]
    cid_b = company_b["id"]
    headers = {"User-Agent": BROWSER_UA}

    # 1. API key can read GET .../gebyr, but NEVER accept POST .../gebyravtale!
    key_hdr = agent_header(client, cid_a, scopes=["read", "write", "post"])
    read_by_key = client.get(
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/gebyr",
        headers=key_hdr,
    )
    assert read_by_key.status_code == 200, read_by_key.text

    post_by_key = client.post(
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/gebyravtale",
        json={"accepted": True, "terms_version": ztl_service.PSD2_FEE_TERMS_VERSION},
        headers={**key_hdr, **headers},
    )
    assert post_by_key.status_code == 403, post_by_key.text
    assert post_by_key.json()["code"] == "not_for_agent_keys"

    # 2. Invalid terms_version or bad email is rejected with 422.
    bad_ver = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/gebyravtale",
        json={"accepted": True, "terms_version": "old-version"},
        headers=headers,
    )
    assert bad_ver.status_code == 422
    assert bad_ver.json()["code"] == "invalid_open_banking_request"

    bad_email = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/gebyravtale",
        json={
            "accepted": True,
            "terms_version": ztl_service.PSD2_FEE_TERMS_VERSION,
            "billing_email": "not-an-email",
        },
        headers=headers,
    )
    assert bad_email.status_code == 422

    # 3. Non-owner (admin lacks billing:manage) is refused with 403 permission_denied.
    admin_email = "admin-fee-test@example.no"
    join_company(client, cid_a, email=admin_email, role="admin")
    admin_login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": admin_email, "password": PASSWORD},
    )
    assert admin_login.status_code == 200
    admin_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/gebyravtale",
        json={"accepted": True, "terms_version": ztl_service.PSD2_FEE_TERMS_VERSION},
        headers=headers,
    )
    assert admin_refused.status_code == 403, admin_refused.text
    assert admin_refused.json()["code"] == "permission_denied"

    # 4. Log back in as owner of Company A, accept on Company A -> Company B stays unaffected.
    owner_login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": sess_a["user"]["email"], "password": PASSWORD},
    )
    assert owner_login.status_code == 200
    acc_a = _accept_fee_agreement(client, cid_a)
    assert acc_a["accepted"] is True

    fee_b = client.get(f"/api/v1/companies/{cid_b}/betalinger/bankkobling/gebyr")
    assert fee_b.status_code == 200
    assert fee_b.json()["accepted"] is False

    # 5. Add a second owner to both companies, erase the first owner, and check FK nullification.
    owner2_email = "owner2-fee-test@example.no"
    join_company(client, cid_a, email=owner2_email, role="owner")
    # Re-login as first owner so we can add a second owner to Company B as well.
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": sess_a["user"]["email"], "password": PASSWORD},
        ).status_code
        == 200
    )
    join_company(client, cid_b, email="owner2b-fee-test@example.no", role="owner")
    # Re-login as first owner and delete account.
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": sess_a["user"]["email"], "password": PASSWORD},
        ).status_code
        == 200
    )
    erase = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erase.status_code == 204, erase.text

    sessions: async_sessionmaker[AsyncSession] = client.app.dependency_overrides[  # type: ignore[attr-defined]
        get_import_sessions
    ]()

    async def _load_agreement() -> BankPaymentFeeAgreement | None:
        async with sessions() as db:
            agreement = await db.scalar(
                select(BankPaymentFeeAgreement).where(BankPaymentFeeAgreement.company_id == cid_a)
            )
            assert agreement is None or isinstance(agreement, BankPaymentFeeAgreement)
            return agreement

    assert client.portal is not None
    row = client.portal.call(_load_agreement)
    assert row is not None
    assert row.accepted is True
    assert row.accepted_by_user_id is None


def test_idempotent_fee_recording_for_domestic_payroll_international_and_non_completed(
    client: TestClient,
    fake_ztl: FakeZtlServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "ztl-fee-test-webhook-secret"
    monkeypatch.setenv("ZTL_WEBHOOK_SIGNING_SECRET", secret)
    get_settings.cache_clear()
    # Pin clock to a Wednesday morning so international FX weekend market closure does not block.
    wednesday = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
    monkeypatch.setattr(ztl_service, "utc_now", lambda: wednesday)

    company, _ = _create_company(client)
    cid = company["id"]
    headers = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    _accept_fee_agreement(client, cid)

    due_iso = (wednesday.date() + timedelta(days=2)).isoformat()

    # 1. Domestic completed payment -> 2.50 kr
    dom_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Leverandør 1 AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "1500.00",
                    "due_date": due_iso,
                    "kid": VALID_KID,
                }
            ],
        },
        headers=headers,
    )
    assert dom_res.status_code == 201, dom_res.text
    dom_instr = dom_res.json()["instructions"][0]

    # 2. Domestic payment that ends Cancelled/Rejected -> 0 kr (no entry!)
    rej_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Leverandør Avvist AS",
                    "creditor_account": CREDITOR_NO_2,
                    "amount": "900.00",
                    "due_date": due_iso,
                    "message": "Avvist test",
                }
            ],
        },
        headers=headers,
    )
    assert rej_res.status_code == 201, rej_res.text
    rej_instr = rej_res.json()["instructions"][0]

    # 3. International completed payment -> 0.00 kr
    intl_res = write(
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
                    "amount": "200.00",
                    "currency": "EUR",
                    "due_date": due_iso,
                    "message": "Inv DE-1",
                    "creditor_street": "Hauptstrasse",
                    "creditor_post_code": "10115",
                    "creditor_city": "Berlin",
                }
            ],
        },
        headers=headers,
    )
    assert intl_res.status_code == 201, intl_res.text
    intl_instr = intl_res.json()["instructions"][0]

    # 4. Payroll with 4 employees: 3 Completed (3 * 5.00 = 15.00 kr), 1 Rejected (0 kr)
    pr_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
        json={
            "connected_account_id": acct_id,
            "due_date": due_iso,
            "recipients": [
                {"name": "Ansatt 1", "account": CREDITOR_NO, "amount": "20000.00"},
                {"name": "Ansatt 2", "account": CREDITOR_NO_2, "amount": "21000.00"},
                {"name": "Ansatt 3", "account": CREDITOR_NO, "amount": "22000.00"},
                {"name": "Ansatt 4", "account": CREDITOR_NO_2, "amount": "23000.00"},
            ],
        },
        headers=headers,
    )
    assert pr_res.status_code == 201, pr_res.text
    pr_instr = pr_res.json()["payroll_instruction"]
    pr_txs = pr_instr["payroll_transactions"]
    assert len(pr_txs) == 4

    # While everything is Unsigned -> 0 fee entries!
    fee_before = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyr").json()
    assert fee_before["unbilled_total_excl_vat"] == "0.00"
    assert fee_before["recent_entries"] == []

    # Deliver non-completed webhook statuses first -> still 0 fee entries!
    non_completed = (
        "PartlySigned",
        "InProgress",
        "Pending",
        "Cancelled",
        "Rejected",
        "Failed",
    )
    for idx, st_val in enumerate(non_completed):
        payload = {
            "id": f"evt-noncomp-{idx}",
            "type": "PAYMENT_STATUS_CHANGED",
            "occurredAt": f"2026-12-16T10:0{idx}:00Z",
            "data": {"paymentId": rej_instr["external_payment_id"], "status": st_val},
        }
        raw = json.dumps(payload).encode()
        wh = client.post(
            "/api/v1/webhooks/ztl",
            content=raw,
            headers=_signed_webhook_headers(secret, raw, "PAYMENT_STATUS_CHANGED", f"del-nc-{idx}"),
        )
        assert wh.status_code == 200

    fee_noncomp = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyr").json()
    assert fee_noncomp["unbilled_total_excl_vat"] == "0.00"
    assert fee_noncomp["recent_entries"] == []

    # Deliver Completed via webhook for domestic payment, then poll twice (idempotency!).
    dom_wh_body = json.dumps(
        {
            "id": "evt-dom-done-1",
            "type": "PAYMENT_STATUS_CHANGED",
            "occurredAt": "2026-12-16T11:00:00Z",
            "data": {"paymentId": dom_instr["external_payment_id"], "status": "Completed"},
        }
    ).encode()
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=dom_wh_body,
            headers=_signed_webhook_headers(
                secret, dom_wh_body, "PAYMENT_STATUS_CHANGED", "del-dom-1"
            ),
        ).status_code
        == 200
    )
    # Verify webhook alone recorded the 2.50 kr domestic fee immediately!
    fee_after_dom_wh = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyr").json()
    assert fee_after_dom_wh["unbilled_domestic_count"] == 1
    assert fee_after_dom_wh["unbilled_total_excl_vat"] == "2.50"

    # Duplicate webhook with new event_id + status poll -> must NOT double-bill!
    dom_wh_body_2 = json.dumps(
        {
            "id": "evt-dom-done-2",
            "type": "PAYMENT_STATUS_CHANGED",
            "occurredAt": "2026-12-16T11:01:00Z",
            "data": {"paymentId": dom_instr["external_payment_id"], "status": "Completed"},
        }
    ).encode()
    assert (
        client.post(
            "/api/v1/webhooks/ztl",
            content=dom_wh_body_2,
            headers=_signed_webhook_headers(
                secret, dom_wh_body_2, "PAYMENT_STATUS_CHANGED", "del-dom-2"
            ),
        ).status_code
        == 200
    )
    fake_ztl.payment_statuses[dom_instr["external_payment_id"]] = {"status": "Completed"}
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{dom_instr['id']}/oppdater",
            headers=headers,
        ).status_code
        == 200
    )

    # Complete international payment via polling -> 0.00 kr recorded once.
    fake_ztl.payment_statuses[intl_instr["external_payment_id"]] = {"status": "Completed"}
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{intl_instr['id']}/oppdater",
            headers=headers,
        ).status_code
        == 200
    )

    # Complete 3 of 4 payroll employees (2 via webhook, 1 via poll; 4th Rejected).
    for idx in (0, 1):
        p_body = json.dumps(
            {
                "id": f"evt-pr-{idx}",
                "type": "PAYROLL_STATUS_CHANGED",
                "occurredAt": f"2026-12-16T11:1{idx}:00Z",
                "data": {
                    "payrollId": pr_instr["external_payment_id"],
                    "endToEndId": pr_txs[idx]["endToEndId"],
                    "status": "Completed",
                },
            }
        ).encode()
        assert (
            client.post(
                "/api/v1/webhooks/ztl",
                content=p_body,
                headers=_signed_webhook_headers(
                    secret, p_body, "PAYROLL_STATUS_CHANGED", f"del-pr-{idx}"
                ),
            ).status_code
            == 200
        )

    fake_ztl.payroll_statuses[pr_instr["external_payment_id"]] = [
        {"endToEndId": pr_txs[0]["endToEndId"], "payrollStatus": "Completed"},
        {"endToEndId": pr_txs[1]["endToEndId"], "payrollStatus": "Completed"},
        {"endToEndId": pr_txs[2]["endToEndId"], "payrollStatus": "Completed"},
        {
            "endToEndId": pr_txs[3]["endToEndId"],
            "payrollStatus": "Rejected",
            "payrollStatusReason": "InvalidAccount",
        },
    ]
    # Poll payroll twice to verify idempotency.
    for _ in range(2):
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{pr_instr['id']}/oppdater",
                headers=headers,
            ).status_code
            == 200
        )

    fee_after = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyr").json()
    assert fee_after["unbilled_domestic_count"] == 1
    assert fee_after["unbilled_payroll_count"] == 3
    assert fee_after["unbilled_international_count"] == 1
    assert fee_after["unbilled_total_excl_vat"] == "17.50"  # 2.50 + 3*5.00 + 0.00
    assert fee_after["unbilled_total_incl_vat"] == "21.88"  # 17.50 * 1.25 = 21.875 -> 21.88
    assert fee_after["remaining_to_threshold_nok"] == "82.50"
    assert fee_after["threshold_reached"] is False
    assert len(fee_after["recent_entries"]) == 5

    # Verify overview and bankkobling status expose matching summary fields.
    ov = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt").json()
    assert ov["fee_agreement_accepted"] is True
    assert ov["unbilled_fee_total_nok"] == "17.50"
    assert ov["fee_billing_threshold_nok"] == "100.00"

    # Verify DB row count directly.
    sessions: async_sessionmaker[AsyncSession] = client.app.dependency_overrides[  # type: ignore[attr-defined]
        get_import_sessions
    ]()

    async def _count_entries() -> int:
        async with sessions() as db:
            rows = list(
                await db.scalars(
                    select(BankPaymentFeeEntry).where(BankPaymentFeeEntry.company_id == cid)
                )
            )
            return len(rows)

    assert client.portal is not None
    assert client.portal.call(_count_entries) == 5
    # Touch unused import to keep ruff clean while asserting BankPaymentInstruction exists.
    assert BankPaymentInstruction.__tablename__ == "bank_payment_instruction"


def test_psd2_fee_confirm_preference_and_env_rates(
    client: TestClient,
    fake_ztl: FakeZtlServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Per-payment fee confirmation preference persists via /account/preferences,
    never bypasses the mandatory company fee agreement gate, and env fee overrides
    flow dynamically through /gebyr and 403 error details."""
    company, _ = _create_company(client)
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    monkeypatch.setenv("ZTL_REQUIRE_PAID_PLAN", "true")
    monkeypatch.setenv("ZTL_REQUIRE_FEE_AGREEMENT", "true")
    monkeypatch.setenv("ZTL_DOMESTIC_PAYMENT_FEE_NOK", "3.75")
    monkeypatch.setenv("ZTL_PAYROLL_PAYMENT_FEE_NOK", "6.50")
    monkeypatch.setenv("ZTL_INTERNATIONAL_PAYMENT_FEE_NOK", "1.25")
    monkeypatch.setenv("ZTL_FEE_BILLING_THRESHOLD_NOK", "150.00")
    get_settings.cache_clear()
    _set_plan_policy(monkeypatch, allowed=True, plan_code="start")

    me0 = client.get("/api/v1/auth/me")
    assert me0.status_code == 200
    assert me0.json()["user"]["hide_psd2_payment_fee_confirm"] is False

    # Env fee settings flow directly through GET .../gebyr (never hardcoded).
    fee = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyr")
    assert fee.status_code == 200, fee.text
    fee_data = fee.json()
    assert fee_data["domestic_fee_nok"] == "3.75"
    assert fee_data["payroll_fee_nok"] == "6.50"
    assert fee_data["international_fee_nok"] == "1.25"
    assert fee_data["billing_threshold_nok"] == "150.00"
    assert fee_data["fee_agreement_required"] is True
    assert fee_data["accepted"] is False

    # Enable "don't show this again" on account preferences without touching language/invite pref.
    upd = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"hide_psd2_payment_fee_confirm": True},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json() == {
        "preferred_language": "nb",
        "hide_agent_invite_warning": False,
        "hide_psd2_payment_fee_confirm": True,
        "mottak_direct_account": False,
        "favorite_nav_paths": [],
    }
    me1 = client.get("/api/v1/auth/me")
    assert me1.status_code == 200
    assert me1.json()["user"]["hide_psd2_payment_fee_confirm"] is True

    # Updating another preference preserves hide_psd2_payment_fee_confirm=True.
    upd2 = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"preferred_language": "en"},
    )
    assert upd2.status_code == 200
    assert upd2.json()["hide_psd2_payment_fee_confirm"] is True

    # Hiding the per-payment confirmation popup MUST NEVER bypass the fee agreement gate.
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "kind": "domestic",
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "250.00",
                    "currency": "NOK",
                    "due_date": (date.today() + timedelta(days=2)).isoformat(),
                    "kid": VALID_KID,
                }
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "open_banking_fee_agreement_required"
    assert "3,75 kr" in blocked.json()["detail"] or "3.75" in blocked.json()["detail"]
    assert "6,50 kr" in blocked.json()["detail"] or "6.50" in blocked.json()["detail"]
    assert "1,25 kr" in blocked.json()["detail"] or "1.25" in blocked.json()["detail"]
    assert "150 kr" in blocked.json()["detail"] or "150" in blocked.json()["detail"]

    # Agent keys cannot toggle hide_psd2_payment_fee_confirm.
    agent_headers = agent_header(client, cid, scopes=("read", "write"))
    refused = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"hide_psd2_payment_fee_confirm": False},
        headers=agent_headers,
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "not_for_agent_keys"
