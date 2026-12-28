"""API, security, role, bulk-booking, and OAuth tests for third-party commerce connectors."""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.core.field_crypto import FIELD_ENC_PREFIX
from myntos.domain.koblinger import sync as koblinger_sync
from tests.conftest import agent_header, register, verify_latest_email, write

ORGNR_A = "910000004"
ORGNR_B = "910000012"


def _create_company(
    client: TestClient,
    *,
    orgnr: str = ORGNR_A,
    email: str = "owner@koblinger.no",
    name: str = "Kobling Test AS",
) -> dict[str, Any]:
    session = register(client, email=email, organization_name=f"{name} konto")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "address_line": "Fjordveien 2",
            "postal_code": "0150",
            "city": "Oslo",
            "vat_registered": True,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _invite_user(
    owner_client: TestClient,
    company_id: int,
    *,
    email: str,
    role: str,
) -> TestClient:
    invited = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": email, "role": role},
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]
    other = TestClient(owner_client.app, base_url=str(owner_client.base_url))
    register(other, email=email)
    verify_latest_email(other, email=email)
    accepted = write(other, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    return other


def _sign_and_post(
    client: TestClient,
    public_id: str,
    secret: str,
    payload: dict[str, Any],
) -> Any:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Myntos-Signature": f"sha256={sig}",
        },
    )


def test_catalog_crud_secret_redaction_rotate_and_delete(client: TestClient) -> None:
    company = _create_company(client)
    cid = company["id"]

    # Catalog lists all 9 providers dynamically
    cat = client.get(f"/api/v1/companies/{cid}/koblinger/katalog")
    assert cat.status_code == 200, cat.text
    providers = cat.json()["providers"]
    assert len(providers) == 9
    assert {p["slug"] for p in providers} == {
        "stripe",
        "shopify",
        "woocommerce",
        "vipps",
        "klarna",
        "zettle",
        "sumup",
        "folio",
        "generic_webhook",
    }

    # Create a Stripe connection (verify_on_create=False to stay offline)
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe Nettbutikk",
            "credentials": {"api_key": "rk_live_super_secret_key"},
            "config": {"default_tax_code": "3"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    conn = body["connection"]
    assert conn["provider"] == "stripe"
    assert conn["display_name"] == "Stripe Nettbutikk"
    assert body["webhook_secret"] is not None
    # Secret API key must NEVER leak back in the response
    assert "rk_live_super_secret_key" not in created.text

    # Listing connections never leaks secrets or full webhook_secret
    listed = client.get(f"/api/v1/companies/{cid}/koblinger")
    assert listed.status_code == 200
    assert "rk_live_super_secret_key" not in listed.text
    assert body["webhook_secret"] not in listed.text

    # Patch display name and pause
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/koblinger/{conn['id']}",
        json={"display_name": "Stripe Hovedkonto", "status": "paused", "auto_post": True},
    )
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "Stripe Hovedkonto"
    assert updated.json()["status"] == "paused"
    assert updated.json()["auto_post"] is True

    # Rotate webhook secret returns a fresh secret
    rotated = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/{conn['id']}/roter-webhook",
    )
    assert rotated.status_code == 200
    assert rotated.json()["webhook_secret"] != body["webhook_secret"]

    # Delete removes connection cleanly
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/koblinger/{conn['id']}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/companies/{cid}/koblinger").json()["connections"] == []


def test_roles_agent_keys_and_cross_company_isolation(client: TestClient) -> None:
    company = _create_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "generic_webhook",
            "display_name": "Kasse A",
            "verify_connection": False,
        },
    )
    assert created.status_code == 201
    conn = created.json()["connection"]
    secret = created.json()["webhook_secret"]

    # Member can list connections & events, but CANNOT create/edit/delete connections (403)
    member = _invite_user(client, cid, email="medlem@koblinger.no", role="member")
    assert member.get(f"/api/v1/companies/{cid}/koblinger").status_code == 200
    assert (
        write(
            member,
            "POST",
            f"/api/v1/companies/{cid}/koblinger",
            json={"provider": "generic_webhook", "verify_connection": False},
        ).status_code
        == 403
    )

    # Viewer can read & preview, but CANNOT book or ignore
    viewer = _invite_user(client, cid, email="leser@koblinger.no", role="viewer")
    hook = _sign_and_post(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "role-ev-1",
            "event_kind": "settlement",
            "event_date": "2026-04-20",
            "reference": "ROLE-1",
            "currency": "NOK",
            "sales_lines": [{"tax_code": "3", "gross_amount": "500.00"}],
            "fees": "10.00",
            "net_amount": "490.00",
        },
    )
    assert hook.status_code == 200
    ev_id = hook.json()["event_ids"][0]
    assert (
        write(
            viewer,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/forhandsvis",
            json={},
        ).status_code
        == 200
    )
    assert (
        write(
            viewer,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
            json={},
        ).status_code
        == 403
    )

    # Employee (ansatt) gets 403 on all books routes
    emp = _invite_user(client, cid, email="ansatt@koblinger.no", role="ansatt")
    assert emp.get(f"/api/v1/companies/{cid}/koblinger").status_code == 403
    assert emp.get(f"/api/v1/companies/{cid}/koblinger/hendelser").status_code == 403

    # Agent key can read catalog & events, but is REFUSED on connection CRUD
    hdr = agent_header(client, cid, scopes=["read", "write", "post"])
    assert client.get(f"/api/v1/companies/{cid}/koblinger/katalog", headers=hdr).status_code == 200
    assert (
        client.post(
            f"/api/v1/companies/{cid}/koblinger",
            headers=hdr,
            json={"provider": "generic_webhook", "verify_connection": False},
        ).status_code
        == 403
    )

    # Another company cannot access this connection or event
    other_client = TestClient(client.app, base_url=str(client.base_url))
    _create_company(other_client, orgnr=ORGNR_B, email="other@koblinger.no", name="Annet AS")
    assert other_client.get(f"/api/v1/companies/{cid}/koblinger").status_code in {403, 404}


def test_bulk_book_ignore_restore_and_invalid_webhook_signature(client: TestClient) -> None:
    company = _create_company(client, email="bulk@koblinger.no")
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "generic_webhook",
            "display_name": "Kasse Bulk",
            "verify_connection": False,
        },
    )
    conn = created.json()["connection"]
    secret = created.json()["webhook_secret"]

    # Bad signature returns 401
    bad = client.post(
        f"/api/v1/webhooks/koblinger/{conn['public_id']}",
        content=b"{}",
        headers={"X-Myntos-Signature": "sha256=invalid"},
    )
    assert bad.status_code == 401

    # Stage 2 clean events + 1 needs_review event (0% VAT on VAT-registered company)
    for idx in (1, 2):
        r = _sign_and_post(
            client,
            conn["public_id"],
            secret,
            {
                "event_id": f"bulk-clean-{idx}",
                "event_kind": "settlement",
                "event_date": f"2026-04-2{idx}",
                "reference": f"BLK-{idx}",
                "currency": "NOK",
                "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
                "fees": "25.00",
                "net_amount": "1225.00",
            },
        )
        assert r.status_code == 200

    review_r = _sign_and_post(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "bulk-review-1",
            "event_kind": "settlement",
            "event_date": "2026-04-23",
            "reference": "BLK-REV",
            "currency": "NOK",
            "sales_lines": [{"vat_rate_pct": "0", "gross_amount": "500.00"}],
            "fees": "10.00",
            "net_amount": "490.00",
        },
    )
    review_id = review_r.json()["event_ids"][0]

    # Bulk book books the 2 clean events and skips the needs_review event
    bulk = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/bokfor-alle",
        json={"connection_id": conn["id"]},
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["booked_count"] == 2
    assert len(bulk.json()["booked_voucher_nos"]) == 2

    # Ignore & restore the needs_review event
    ign = write(client, "POST", f"/api/v1/companies/{cid}/koblinger/hendelser/{review_id}/ignorer")
    assert ign.status_code == 200
    assert ign.json()["status"] == "ignored"

    rest = write(
        client, "POST", f"/api/v1/companies/{cid}/koblinger/hendelser/{review_id}/gjenopprett"
    )
    assert rest.status_code == 200
    assert rest.json()["status"] == "needs_review"


def test_oauth_start_requires_config_and_returns_authorize_url_when_configured(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    company = _create_company(client, email="oauth@koblinger.no")
    cid = company["id"]

    # Without env vars configured, OAuth start returns 400 connector_o_auth_not_configured
    unconfigured = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
        json={"config": {"shop_domain": "nordlys-butikk.myshopify.com"}},
    )
    assert unconfigured.status_code == 400
    assert unconfigured.json()["code"] == "connector_o_auth_not_configured"

    # With Shopify client credentials set, OAuth start builds signed authorize_url
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "shopify_cid_test")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "shopify_csec_test")
    get_settings.cache_clear()
    try:
        started = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
            json={
                "display_name": "Nordlys Shopify",
                "config": {"shop_domain": "nordlys-butikk.myshopify.com"},
            },
        )
        assert started.status_code == 200, started.text
        url = started.json()["authorize_url"]
        assert url.startswith("https://nordlys-butikk.myshopify.com/admin/oauth/authorize?")
        assert "client_id=shopify_cid_test" in url
        assert "state=" in url
    finally:
        get_settings.cache_clear()


def test_sync_endpoint_with_mocked_http_dedupes_and_handles_auth_error_and_pause(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    company = _create_company(client, email="sync@koblinger.no")
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe Live",
            "credentials": {"api_key": "rk_test_sync_123"},
            "config": {"default_tax_code": "3"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    mode = {"fail_auth": False}

    def handler(req: httpx.Request) -> httpx.Response:
        if mode["fail_auth"]:
            return httpx.Response(401, json={"error": {"message": "Invalid API key"}})
        if req.url.path == "/v1/payouts":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "po_sync_1",
                            "amount": 122500,
                            "currency": "nok",
                            "arrival_date": 1776211200,
                            "status": "paid",
                        }
                    ]
                },
            )
        if req.url.path == "/v1/balance_transactions":
            return httpx.Response(
                200,
                json={
                    "data": [{"type": "charge", "amount": 125000, "fee": 2500, "net": 122500}],
                    "has_more": False,
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    # First sync creates 1 staged event
    s1 = write(client, "POST", f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser", json={})
    assert s1.status_code == 200, s1.text
    assert s1.json()["created_count"] == 1
    assert s1.json()["duplicate_count"] == 0

    # Second sync deduplicates cleanly
    s2 = write(client, "POST", f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser", json={})
    assert s2.status_code == 200, s2.text
    assert s2.json()["created_count"] == 0
    assert s2.json()["duplicate_count"] == 1

    # Upstream 401 marks connection status='error' with last_error_code='connector_auth'
    mode["fail_auth"] = True
    s3 = write(client, "POST", f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser", json={})
    assert s3.status_code == 400
    assert s3.json()["code"] == "connector_auth"
    listed = client.get(f"/api/v1/companies/{cid}/koblinger").json()["connections"]
    assert listed[0]["status"] == "error"
    assert listed[0]["last_error_code"] == "connector_auth"

    # Paused connection refuses manual sync cleanly
    paused = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}",
        json={"status": "paused"},
    )
    assert paused.status_code == 200
    s4 = write(client, "POST", f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser", json={})
    assert s4.status_code == 400
    assert s4.json()["code"] == "invalid_connector_config"


def test_oauth_callback_roundtrip_cancel_and_tampered_state(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    company = _create_company(client, email="oauthcb@koblinger.no")
    cid = company["id"]

    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "shopify_cid_cb")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "shopify_csec_cb")
    get_settings.cache_clear()
    try:
        started = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
            json={
                "display_name": "Nordlys OAuth",
                "config": {"shop_domain": "nordlys-cb.myshopify.com"},
            },
        )
        assert started.status_code == 200, started.text
        state = parse_qs(urlparse(started.json()["authorize_url"]).query)["state"][0]

        # 1. Cancelled by user -> redirects with kobling_status=avbrutt
        cancelled = client.get(
            "/api/v1/koblinger/oauth/callback",
            params={"error": "access_denied"},
            follow_redirects=False,
        )
        assert cancelled.status_code == 302
        assert "kobling_status=avbrutt" in cancelled.headers["location"]

        # 2. Tampered state signature -> redirects with kobling_status=feil
        tampered = client.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "abc", "state": f"{state}tampered"},
            follow_redirects=False,
        )
        assert tampered.status_code == 302
        assert "kobling_status=feil" in tampered.headers["location"]

        # 3. Valid signed state + mocked Shopify token exchange -> creates encrypted connection
        def token_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/admin/oauth/access_token":
                return httpx.Response(200, json={"access_token": "shpat_oauth_secret_999"})
            return httpx.Response(404)

        monkeypatch.setattr(
            koblinger_sync,
            "build_connector_http_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(token_handler)),
        )
        cb_params = {"code": "valid_code", "shop": "nordlys-cb.myshopify.com", "state": state}
        cb_sig = hmac.new(
            b"shopify_csec_cb", urlencode(sorted(cb_params.items())).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        ok = client.get(
            "/api/v1/koblinger/oauth/callback",
            params={**cb_params, "hmac": cb_sig},
            follow_redirects=False,
        )
        assert ok.status_code == 302
        assert "kobling_status=ok" in ok.headers["location"]
        assert "kobling_leverandor=shopify" in ok.headers["location"]

        conns = client.get(f"/api/v1/companies/{cid}/koblinger").json()["connections"]
        assert len(conns) == 1
        assert conns[0]["provider"] == "shopify"
        assert conns[0]["display_name"] == "Nordlys OAuth"
        assert conns[0]["auth_mode"] == "oauth2"
        assert "shpat_oauth_secret_999" not in json.dumps(conns)
    finally:
        get_settings.cache_clear()


def test_credentials_encrypted_at_rest_and_wiped_on_company_closure(
    client: TestClient,
    monkeypatch: Any,
    database_url: str,
) -> None:
    """GDPR art. 32 & 5(1)(e): secrets encrypted with AES-256-GCM at rest and wiped on close."""
    db_path = database_url.removeprefix("sqlite+aiosqlite:///")
    enc_key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", enc_key)
    get_settings.cache_clear()
    try:
        company = _create_company(client, email="encclose@koblinger.no")
        cid = company["id"]

        created = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger",
            json={
                "provider": "stripe",
                "display_name": "Stripe Kryptert",
                "credentials": {"api_key": "rk_live_must_be_encrypted"},
                "config": {"default_tax_code": "3"},
                "auto_post": True,
                "verify_connection": False,
            },
        )
        assert created.status_code == 201, created.text
        conn = created.json()["connection"]
        wh_secret = created.json()["webhook_secret"]

        # Verify raw SQLite DB columns hold AES-256-GCM ciphertext, never plaintext
        def _read_raw_row() -> tuple[Any, ...]:
            with sqlite3.connect(db_path) as sqldb:
                row = sqldb.execute(
                    "SELECT status, auto_post, sync_interval_minutes, "
                    "credentials_encrypted, webhook_secret_encrypted "
                    "FROM commerce_connection WHERE id = ?",
                    (conn["id"],),
                ).fetchone()
                assert row is not None
                return tuple(row)

        raw_before = _read_raw_row()
        assert str(raw_before[3]).startswith(FIELD_ENC_PREFIX)
        assert "rk_live_must_be_encrypted" not in str(raw_before[3])
        assert str(raw_before[4]).startswith(FIELD_ENC_PREFIX)
        assert wh_secret not in str(raw_before[4])

        # Stage & book one generic webhook event so the company has statutory books (5-year lock)
        wh_conn_res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger",
            json={
                "provider": "generic_webhook",
                "display_name": "Kasse Lukk",
                "config": {"default_tax_code": "3"},
                "auto_post": True,
                "verify_connection": False,
            },
        )
        assert wh_conn_res.status_code == 201
        wh_conn = wh_conn_res.json()["connection"]
        wh_conn_secret = wh_conn_res.json()["webhook_secret"]
        staged = _sign_and_post(
            client,
            wh_conn["public_id"],
            wh_conn_secret,
            {
                "event_id": "close-booked-1",
                "event_kind": "settlement",
                "event_date": "2026-04-20",
                "reference": "CLS-1",
                "currency": "NOK",
                "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
                "fees": "25.00",
                "net_amount": "1225.00",
            },
        )
        assert staged.status_code == 200
        assert staged.json()["auto_booked_count"] == 1

        # Close company -> retained 5 years, but connections immediately paused & secrets wiped!
        closed = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/sletting",
            json={"company_name": company["name"]},
        )
        assert closed.status_code == 200, closed.text
        assert closed.json()["outcome"] == "kept"

        raw_after = _read_raw_row()
        assert raw_after[0] == "paused"
        assert bool(raw_after[1]) is False
        assert raw_after[2] == 0
        assert raw_after[3] is None
        assert raw_after[4] is None

        # Inbound webhook to closed company immediately returns 404
        after_hook = _sign_and_post(
            client,
            wh_conn["public_id"],
            wh_conn_secret,
            {
                "event_id": "close-after-2",
                "event_kind": "settlement",
                "event_date": "2026-04-21",
                "reference": "CLS-2",
                "currency": "NOK",
                "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
                "fees": "25.00",
                "net_amount": "1225.00",
            },
        )
        assert after_hook.status_code == 404
    finally:
        get_settings.cache_clear()


def test_production_fails_closed_without_encryption_key(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    """In production without an encryption key, storing secrets must fail closed (503)."""
    company = _create_company(client, email="failclosed@koblinger.no")
    cid = company["id"]

    # Force production environment check without any encryption key configured
    from myntos.domain.koblinger import service as koblinger_service

    monkeypatch.setattr(koblinger_service, "is_field_encryption_configured", lambda _s=None: False)

    class _ProdSettings:
        environment = "production"

    monkeypatch.setattr(koblinger_service, "get_settings", _ProdSettings)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe Prod",
            "credentials": {"api_key": "rk_live_blocked"},
            "verify_connection": False,
        },
    )
    assert res.status_code == 503
    assert res.json()["code"] == "connector_encryption_unavailable"
