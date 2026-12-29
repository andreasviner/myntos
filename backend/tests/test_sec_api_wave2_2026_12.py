"""Wave 2 security regression tests for FastAPI v1 routes (December 2026)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.payment_models import BankConnectedAccount
from myntos.domain.notifications import email_reminders
from myntos.integrations import ademico, ztl_service
from myntos.integrations.altinn import systemuser as altinn_systemuser
from myntos.main import create_app
from tests.conftest import (
    agent_header,
    insert_bank_connected_account,
    insert_bank_consent,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import create_company

ORG_A = "910000012"
ANSATT_ORIGIN = "https://ansatt.myntos.no"


def _setup_as(client: TestClient, *, email: str) -> tuple[int, int]:
    session = register(client, email=email, full_name="Sikkerhet Wave2")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Sikkerhet Wave2 AS")
    return org_id, int(company["id"])


def test_valuta_valider_requires_write_and_holds_agent_keys(client: TestClient) -> None:
    """Item 8(a): valuta/valider is key_send(psd2=True) + LEDGER_WRITE, not KEY_PREVIEW."""
    app = create_app()
    schema = app.openapi()
    op = schema["paths"]["/api/v1/companies/{company_id}/betalinger/bankkobling/valuta/valider"][
        "post"
    ]
    assert op.get("x-myntos-key-send") is True
    assert op.get("x-myntos-key-psd2") is True
    assert op.get("x-myntos-key-scope") == "post"
    assert not op.get("x-myntos-key-preview")

    _, cid = _setup_as(client, email="valuta-owner@example.no")
    body: dict[str, Any] = {
        "item": {
            "creditor_name": "Berlin GmbH",
            "creditor_account": "DE89370400440532013000",
            "amount": "150.00",
            "due_date": (oslo_today() + timedelta(days=5)).isoformat(),
            "currency": "EUR",
            "creditor_country": "DE",
            "creditor_bic": "COBADEFFXXX",
            "message": "Invoice 100",
        }
    }

    # Full-scope agent key MUST hold for approval (202), never call ZTL directly.
    headers = agent_header(client, cid, scopes=["read", "write", "post"])
    res_agent = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/valuta/valider",
        json=body,
        headers=headers,
    )
    assert res_agent.status_code == 202, res_agent.text
    assert res_agent.json()["code"] == "approval_pending"

    # Viewer lacks LEDGER_WRITE -> 403 (join_company leaves client signed in as viewer).
    join_company(client, cid, email="valuta-viewer@example.no", role="viewer")
    res_viewer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/valuta/valider",
        json=body,
    )
    assert res_viewer.status_code == 403, res_viewer.text


def test_pain001_get_is_readonly_and_post_eksporter_enforces_csrf_and_human_only(
    client: TestClient,
) -> None:
    """Item 9: GET pain001.xml never mutates state; first export requires human POST + CSRF."""
    _, cid = _setup_as(client, email="pain001-owner@example.no")
    acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Driftskonto"},
    )
    assert acct.status_code == 201, acct.text
    bank_account_id = int(acct.json()["id"])

    batch_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": bank_account_id,
            "execution_date": (oslo_today() + timedelta(days=2)).isoformat(),
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "creditor_name": "Leverandor AS",
                    "creditor_account": "15062033158",
                    "amount": "250.00",
                    "message": "Faktura 123",
                }
            ],
        },
    )
    assert batch_res.status_code == 201, batch_res.text
    batch_id = int(batch_res.json()["id"])

    approve = write(
        client, "POST", f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn"
    )
    assert approve.status_code == 200, approve.text
    assert approve.json()["status"] == "godkjent"

    # GET pain001.xml on an unexported godkjent batch refuses with 409 and does not mutate.
    get_before = client.get(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain001.xml"
    )
    assert get_before.status_code == 409, get_before.text
    assert get_before.json()["code"] == "payment_batch_state"
    still_godkjent = client.get(f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}")
    assert still_godkjent.json()["status"] == "godkjent"
    assert still_godkjent.json()["exported_at"] is None

    # POST eksporter-pain001 without trusted Origin (cookie CSRF) -> 403.
    csrf_res = client.post(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001",
        headers={"Origin": "https://evil.example"},
    )
    assert csrf_res.status_code == 403, csrf_res.text

    # Agent key cannot call POST eksporter-pain001 (human-only).
    headers = agent_header(client, cid, scopes=["read", "write", "post"])
    agent_post = client.post(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001",
        headers=headers,
    )
    assert agent_post.status_code == 403, agent_post.text
    assert agent_post.json()["code"] == "not_for_agent_keys"

    # Human POST eksporter-pain001 exports XML and transitions status -> eksportert.
    post_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001",
    )
    assert post_ok.status_code == 200, post_ok.text
    assert "CstmrCdtTrfInitn" in post_ok.text
    exported = client.get(f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}").json()
    assert exported["status"] == "eksportert"
    assert exported["exported_at"] is not None
    assert exported["pain001_sha256"] is not None

    # After export, read-only GET pain001.xml succeeds for agent read keys and viewers.
    agent_get = client.get(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain001.xml",
        headers=headers,
    )
    assert agent_get.status_code == 200, agent_get.text
    assert "CstmrCdtTrfInitn" in agent_get.text


def test_deadline_email_unsubscribe_get_is_readonly_form_and_post_disables(
    client: TestClient,
) -> None:
    """Item 11: GET renders a read-only 1-click POST form; only POST disables emails."""
    reg = register(client, email="unsub-w2@example.no", full_name="Avmelding Test")
    user_id = int(reg["user"]["id"])

    upd = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={"deadline_email_enabled": True},
    )
    assert upd.status_code == 200
    assert upd.json()["deadline_email_enabled"] is True

    token = email_reminders.mint_unsubscribe_token(user_id)
    get_res = client.get(f"/api/v1/account/notifications/deadline-email/unsubscribe?token={token}")
    assert get_res.status_code == 200
    assert "text/html" in get_res.headers["content-type"]
    assert "form-action 'self'" in get_res.headers["content-security-policy"]
    assert '<form method="POST"' in get_res.text
    assert 'name="ui" value="1"' in get_res.text
    # GET MUST NOT mutate preferences (safe against Safe Links / Proofpoint scanners).
    prefs_after_get = client.get("/api/v1/account/notifications/preferences").json()
    assert prefs_after_get["deadline_email_enabled"] is True

    # Submitting the browser confirmation form (POST with ui=1) returns HTML and disables emails.
    form_post = client.post(
        "/api/v1/account/notifications/deadline-email/unsubscribe",
        content=f"token={token}&ui=1",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert form_post.status_code == 200
    assert "text/html" in form_post.headers["content-type"]
    assert "meldt av" in form_post.text.lower() or "avmeldt" in form_post.text.lower()
    prefs_after_post = client.get("/api/v1/account/notifications/preferences").json()
    assert prefs_after_post["deadline_email_enabled"] is False

    # Re-enable and verify RFC 8058 POST returns JSON and disables emails.
    write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={"deadline_email_enabled": True},
    )
    rfc_post = client.post(
        f"/api/v1/account/notifications/deadline-email/unsubscribe?token={token}",
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert rfc_post.status_code == 200
    assert rfc_post.json() == {"unsubscribed": True}
    assert (
        client.get("/api/v1/account/notifications/preferences").json()["deadline_email_enabled"]
        is False
    )

    # Oversized body -> 413.
    big = client.post(
        "/api/v1/account/notifications/deadline-email/unsubscribe",
        content="x" * (20 * 1024),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert big.status_code == 413


def test_ztl_and_peppol_get_routes_are_strictly_readonly_and_saldo_cooldown(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 12: ZTL & Peppol GET routes never poll externally; POST /saldo/oppdater has cooldown."""
    _, cid = _setup_as(client, email="readonly-get@example.no")
    consent_id = insert_bank_consent(client, cid, status="aktiv")
    acct_id = insert_bank_connected_account(client, cid, consent_id=consent_id)

    ztl_calls: list[str] = []

    async def _fail_if_called(*args: Any, **kwargs: Any) -> Any:
        ztl_calls.append("unexpected_external_call")
        raise AssertionError("GET route must never call ZTL externally")

    monkeypatch.setattr(ztl_service, "refresh_onboarding_status", _fail_if_called)
    monkeypatch.setattr(ztl_service, "refresh_consent_status", _fail_if_called)
    monkeypatch.setattr(ztl_service, "refresh_consent_accounts", _fail_if_called)
    monkeypatch.setattr(ztl_service, "refresh_payment_instruction_status", _fail_if_called)

    # GET endpoints remain strictly DB-only even if legacy ?oppdater=true is sent.
    r1 = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding?oppdater=true")
    assert r1.status_code == 200, r1.text
    r2 = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}?oppdater=true"
    )
    assert r2.status_code == 200, r2.text
    r3 = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer?oppdater=true")
    assert r3.status_code == 200, r3.text

    balance_calls = 0

    async def _fake_balance(
        db: Any,
        *,
        company: Any,
        connected_account_id: int,
        psu: Any = None,
        client: Any = None,
        post_io_verify: Any = None,
    ) -> BankConnectedAccount:
        nonlocal balance_calls
        balance_calls += 1
        acct = await ztl_service.get_connected_account(
            db, company=company, connected_account_id=connected_account_id
        )
        acct.booked_balance = Decimal("4200.00")
        acct.available_balance = Decimal("4100.00")
        acct.balance_fetched_at = utc_now()
        await db.flush()
        return acct

    monkeypatch.setattr(ztl_service, "fetch_connected_account_balance", _fake_balance)

    # GET /saldo never calls ZTL.
    r_saldo_get = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo"
    )
    assert r_saldo_get.status_code == 200, r_saldo_get.text
    assert balance_calls == 0

    # First POST /saldo/oppdater calls ZTL once and updates stored balance.
    r_saldo_post1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
    )
    assert r_saldo_post1.status_code == 200, r_saldo_post1.text
    assert r_saldo_post1.json()["booked_balance"] == "4200.00"
    assert balance_calls == 1

    # Immediate second POST /saldo/oppdater hits 60s cooldown -> cached balance, 0 new ZTL calls.
    r_saldo_post2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
    )
    assert r_saldo_post2.status_code == 200, r_saldo_post2.text
    assert r_saldo_post2.json()["booked_balance"] == "4200.00"
    assert balance_calls == 1
    assert ztl_calls == []

    # Viewer cannot call POST .../oppdater refresh endpoints -> 403 (join_company signs in viewer).
    join_company(client, cid, email="readonly-viewer@example.no", role="viewer")
    for path in (
        f"/api/v1/companies/{cid}/betalinger/bankkobling/onboarding/oppdater",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}/oppdater",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/oppdater",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
    ):
        denied = write(client, "POST", path)
        assert denied.status_code == 403, f"expected 403 for viewer on {path}, got {denied.text}"


def test_ansatt_vedlegg_always_approves_and_koblinger_bank_requires_post_scope(
    client: TestClient,
) -> None:
    """Item 13: ansatt/utlegg/.../vedlegg always holds; bank connector sync requires post scope."""
    app = create_app()
    schema = app.openapi()
    vedlegg_op = schema["paths"]["/api/v1/companies/{company_id}/ansatt/utlegg/{claim_id}/vedlegg"][
        "post"
    ]
    assert vedlegg_op.get("x-myntos-always-approve") is True

    _, cid = _setup_as(client, email="koblinger-post@example.no")
    conn_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={"provider": "folio", "credentials": {"api_key": "placeholder"}},
    )
    assert conn_res.status_code == 201, conn_res.text
    conn_id = int(conn_res.json()["connection"]["id"])

    # Write-only agent key is refused with 403 missing_scope on a BankConnectorAdapter.
    write_only = agent_header(client, cid, scopes=["read", "write"])
    denied = client.post(
        f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
        json={},
        headers=write_only,
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "missing_scope"


def test_webhooks_bound_body_size_and_catch_deeply_nested_json_recursion(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 14: Ademico caps body at 1 MiB and both webhooks catch RecursionError on JSON."""
    monkeypatch.setenv("ADEMICO_WEBHOOK_SECRET", "test-ademico-secret")
    monkeypatch.setenv("ADEMICO_CLIENT_ID", "cid")
    monkeypatch.setenv("ADEMICO_CLIENT_SECRET", "csec")
    monkeypatch.setenv("ADEMICO_BASE_URL", "https://peppol.example.test")
    monkeypatch.setenv("ZTL_WEBHOOK_SIGNING_SECRET", "test-ztl-secret")
    monkeypatch.setattr(ademico, "is_configured", lambda: True)
    get_settings.cache_clear()
    try:
        basic = base64.b64encode(b"ademico:test-ademico-secret").decode("ascii")
        ademico_headers = {"Authorization": f"Basic {basic}"}

        # > 1 MiB body -> 413 on /webhooks/ademico.
        oversized = client.post(
            "/api/v1/webhooks/ademico",
            content=b"{" + b" " * (1024 * 1024 + 32) + b"}",
            headers=ademico_headers,
        )
        assert oversized.status_code == 413, oversized.text

        # Deeply nested JSON -> handled safely without 500 RecursionError.
        deep_json = (b"[" * 2000) + (b"]" * 2000)
        deep_ademico = client.post(
            "/api/v1/webhooks/ademico",
            content=deep_json,
            headers=ademico_headers,
        )
        assert deep_ademico.status_code == 200, deep_ademico.text

        # Validly signed deeply nested JSON on /webhooks/ztl -> 400 (never 500 RecursionError).
        ts = str(int(time.time()))
        signed_payload = f"{ts}.".encode() + deep_json
        sig = hmac.new(b"test-ztl-secret", signed_payload, hashlib.sha256).hexdigest()
        deep_ztl = client.post(
            "/api/v1/webhooks/ztl",
            content=deep_json,
            headers={
                "X-ZTL-Webhook-Timestamp": ts,
                "X-ZTL-Webhook-Signature": f"v1={sig}",
            },
        )
        assert deep_ztl.status_code == 400, deep_ztl.text
    finally:
        get_settings.cache_clear()


def test_bounded_pagination_and_list_max_length_caps(client: TestClient) -> None:
    """Item 15: list endpoints enforce limit<=500 and batch/scope lists enforce max_length."""
    _, cid = _setup_as(client, email="bounds-w2@example.no")

    for path in (
        f"/api/v1/companies/{cid}/parties",
        f"/api/v1/companies/{cid}/produkter",
        f"/api/v1/companies/{cid}/tilbud",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        f"/api/v1/companies/{cid}/timer/registreringer",
        f"/api/v1/companies/{cid}/faktura",
    ):
        too_big = client.get(path, params={"limit": 501})
        assert too_big.status_code == 422, f"{path} should reject limit=501"
        too_small = client.get(path, params={"limit": 0})
        assert too_small.status_code == 422, f"{path} should reject limit=0"

    # Uncapped list fields now reject oversized arrays with 422.
    bad_key = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "TooMany", "scopes": ["read"] * 17},
    )
    assert bad_key.status_code == 422, bad_key.text

    bad_batch_key = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={"company_ids": [cid], "name": "TooMany", "approval_scopes": ["write"] * 17},
    )
    assert bad_batch_key.status_code == 422, bad_batch_key.text

    bad_leases = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/fakturer",
        json={"year": oslo_today().year, "month": 1, "lease_ids": list(range(1, 502))},
    )
    assert bad_leases.status_code == 422, bad_leases.text

    bad_oauth_reg = client.post(
        "/api/v1/oauth/register",
        json={
            "client_name": "FloodClient",
            "redirect_uris": ["https://client.example/cb"],
            "grant_types": ["authorization_code"] * 17,
        },
    )
    assert bad_oauth_reg.status_code == 400, bad_oauth_reg.text
    assert bad_oauth_reg.json()["error"] == "invalid_client_metadata"


def test_members_portal_invitations_frister_csp_and_systembruker_fail_closed(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 32: portal invitation projection, .ics CSP headers, and fail-closed remote_orgnr."""
    _, cid = _setup_as(client, email="item32-owner@example.no")

    # 1. Create one admin invitation and one employee invitation.
    inv_admin = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "pending-admin@example.no", "role": "admin"},
    )
    assert inv_admin.status_code == 201, inv_admin.text
    inv_emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "pending-emp@example.no", "role": "ansatt"},
    )
    assert inv_emp.status_code == 201, inv_emp.text

    # Main origin sees both invitations; separated portal origin sees employee invitations only.
    monkeypatch.setenv("ANSATT_BASE_URL", ANSATT_ORIGIN)
    get_settings.cache_clear()
    try:
        all_invs = client.get(f"/api/v1/companies/{cid}/invitations")
        assert all_invs.status_code == 200
        assert {i["role"] for i in all_invs.json()} == {"admin", "ansatt"}

        portal_invs = client.get(
            f"/api/v1/companies/{cid}/invitations",
            headers={"Origin": ANSATT_ORIGIN},
        )
        assert portal_invs.status_code == 200, portal_invs.text
        assert [i["role"] for i in portal_invs.json()] == ["ansatt"]
    finally:
        get_settings.cache_clear()

    # 2. Public .ics calendar feed uses file_response (CSP sandbox + nosniff).
    cal = write(client, "POST", f"/api/v1/companies/{cid}/frister/kalender")
    assert cal.status_code == 200, cal.text
    feed_url = cal.json()["feed_url"]
    feed_path = "/api/v1/" + feed_url.split("/api/v1/", 1)[1]
    ics = client.get(feed_path)
    assert ics.status_code == 200, ics.text
    assert ics.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert ics.headers["x-content-type-options"] == "nosniff"
    assert ics.headers["cache-control"] == "private, no-store"

    # 3. Systembruker refresh fails closed when Altinn returns empty customer_orgnr.
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "mp-client")
    monkeypatch.setenv("MASKINPORTEN_JWK_JSON", '{"kty":"RSA","n":"x","e":"AQAB"}')
    monkeypatch.setenv("ALTINN_SYSTEM_ID", "sys_test_id")
    monkeypatch.setenv("ALTINN_VENDOR_ORGNR", "999888777")
    get_settings.cache_clear()
    try:

        class _FakeTokenProvider:
            async def get_access_token(self, scopes: list[str], **kwargs: Any) -> str:
                del scopes, kwargs
                return "tok"

        async def _fake_create_req(
            *args: Any, **kwargs: Any
        ) -> altinn_systemuser.SystemUserRequest:
            return altinn_systemuser.SystemUserRequest(
                id="req-empty-orgnr",
                external_ref="ext-1",
                status="New",
                customer_orgnr=ORG_A,
                system_id="sys_test_id",
                confirm_url="https://info.altinn.no/confirm",
            )

        async def _fake_get_req_blank(
            *args: Any, **kwargs: Any
        ) -> altinn_systemuser.SystemUserRequest:
            return altinn_systemuser.SystemUserRequest(
                id="req-empty-orgnr",
                external_ref="ext-1",
                status="Accepted",
                customer_orgnr="",
                system_id="sys_test_id",
                confirm_url=None,
            )

        from myntos.api.v1 import systembruker as sysbruker_api

        monkeypatch.setattr(sysbruker_api, "is_systemuser_available", lambda _s=None: True)
        monkeypatch.setattr(sysbruker_api, "get_token_provider", _FakeTokenProvider)
        monkeypatch.setattr(altinn_systemuser, "request_system_user", _fake_create_req)
        monkeypatch.setattr(altinn_systemuser, "get_request", _fake_get_req_blank)

        created_req = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker")
        assert created_req.status_code == 201, created_req.text

        refreshed = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
        assert refreshed.status_code == 409, refreshed.text
        assert refreshed.json()["code"] == "system_user_orgnr_mismatch"
    finally:
        get_settings.cache_clear()
