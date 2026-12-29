"""Pass 2 deep-audit regression tests for ``be-koblinger`` (commerce & bank connectors).

Covers:
1. Post-I/O TOCTOU & canonical locking across ``POST /koblinger`` (``verify_connection=True``),
   ``POST /koblinger/{id}/test``, ``POST /koblinger/{id}/synkroniser`` (human session, agent key,
   and bank sync orphan-blob cleanup), and ``GET /koblinger/oauth/callback`` (live session + 2FA).
2. Generic OAuth callback HPP (duplicate ``code``/``state``/``error``) and control-char rejection.
3. Unconditional ``Company -> CommerceConnection`` locking in ``process_inbound_webhook`` for
   polling-capable webhook providers, OAuth refresh CAS protection against credential clobbering,
   and preserving ``status='paused'`` on stale auth failures.
4. >4300-digit timestamp DoS prevention in Stripe and Generic webhooks, SumUp uppercase-scheme
   pagination guard, URL dot/encoded-traversal rejection, extreme ISO timestamp overflow handling,
   and Shopify non-list ``refunds`` resilience.
5. PostgreSQL ``int32`` ID bounds, ``\\x00`` NUL-byte rejection/stripping, ``Numeric(14, 2)``
   line/balance bounds, and O(1)-memory ``vat_rate_pct`` extreme-exponent quantization.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    OrganizationRole,
    UserSession,
)
from myntos.domain.koblinger import bank_connection_sync
from myntos.domain.koblinger import booking as koblinger_booking
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger._sync_persistence import (
    persist_refreshed_credentials,
    record_connection_auth_error,
    validate_canonical_event_bounds,
)
from myntos.domain.koblinger.adapters import (
    FolioAdapter,
    GenericWebhookAdapter,
    ShopifyAdapter,
    StripeAdapter,
)
from myntos.domain.koblinger.adapters.bank import (
    BankFeedAccount,
    BankFeedBatch,
    BankFeedTransaction,
)
from myntos.domain.koblinger.adapters.base import (
    ConnectionTestResult,
    to_oslo_date,
    validate_external_https_url,
)
from myntos.domain.koblinger.adapters.folio import _clean_text, _parse_decimal
from myntos.domain.koblinger.adapters.sumup import _extract_sumup_next_params
from myntos.domain.koblinger.canonical import (
    AuthMode,
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
    map_vat_rate_to_tax_code,
    serialize_canonical_event,
)
from myntos.domain.koblinger.errors import (
    ConnectionNotFoundError,
    ConnectorAuthError,
    ConnectorEventNotFoundError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company
from tests.conftest import register, write

D = Decimal
ACCOUNT_1 = "15062033158"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _make_company(client: TestClient, *, email: str, orgnr: str) -> tuple[int, int]:
    sess = register(client, email=email)
    user_id = int(sess["user"]["id"])
    org_id = int(sess["memberships"][0]["organization_id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Pass2 Kobling AS",
            "first_financial_year": date.today().year - 1,
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "vat_registered": True,
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
            "bank_account": ACCOUNT_1,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"]), user_id


def _shopify_order_payload(day: date) -> dict[str, Any]:
    return {
        "id": 92001,
        "created_at": f"{day.isoformat()}T10:00:00+02:00",
        "processed_at": f"{day.isoformat()}T10:00:00+02:00",
        "updated_at": f"{day.isoformat()}T10:00:00+02:00",
        "currency": "NOK",
        "financial_status": "paid",
        "taxes_included": True,
        "total_price": "1000.00",
        "payment_gateway_names": ["shopify_payments"],
        "shipping_address": {"country_code": "NO"},
        "line_items": [
            {
                "price": "1000.00",
                "quantity": 1,
                "total_discount": "0.00",
                "gift_card": False,
                "tax_lines": [{"rate": 0.25, "price": "200.00"}],
            }
        ],
        "shipping_lines": [],
        "refunds": [],
    }


def _issue_agent_access_token(
    client: TestClient,
    company_id: int,
    *,
    scopes: list[str] | None = None,
) -> tuple[str, int]:
    en = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/agent-access",
        json={"enabled": True},
    )
    assert en.status_code == 200, en.text
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={
            "name": "Pass2 Sync Key",
            "scopes": scopes or ["read", "write", "post"],
            "approval_scopes": [],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    key_id = int(body["key"]["id"])
    conn_key = body["connection_key"]
    exch = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": conn_key},
    )
    assert exch.status_code == 200, exch.text
    return str(exch.json()["access_token"]), key_id


class _MemStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        key = f"2026/pass2-{len(self.blobs) + 1:08x}.json"
        self.blobs[key] = content
        return key

    async def load(self, key: str) -> bytes:
        return self.blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.blobs.pop(key, None)


# --- 1. Post-I/O TOCTOU guards on create, test, sync, and OAuth callback ------------------


def test_create_with_verify_rechecks_session_role_company_and_2fa_after_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _sessions(client)

    # 1a. Session revoked during verify_connection HTTP I/O -> 401, 0 connections saved.
    cid1, uid1 = _make_company(client, email="p2-create-sess@example.no", orgnr="910000306")

    async def _revoke_session_during_verify(**_kwargs: Any) -> ConnectionTestResult:
        async with sessions() as db:
            rows = list(await db.scalars(select(UserSession).where(UserSession.user_id == uid1)))
            for s in rows:
                s.revoked_at = utc_now()
            await db.commit()
        return ConnectionTestResult(ok=True, message_nb="OK", message_en="OK")

    monkeypatch.setattr(koblinger_sync, "test_connection_live", _revoke_session_during_verify)
    res1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid1}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe Revoked",
            "auth_mode": "api_key",
            "credentials": {"api_key": "rk_test_pass2_1"},
            "verify_connection": True,
        },
    )
    assert res1.status_code == 401, res1.text

    # 1b. Demoted to viewer during verify_connection HTTP I/O -> 403, 0 connections saved.
    cid2, uid2 = _make_company(client, email="p2-create-role@example.no", orgnr="910000314")

    async def _demote_during_verify(**_kwargs: Any) -> ConnectionTestResult:
        async with sessions() as db:
            m = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid2, CompanyMembership.user_id == uid2
                )
            )
            assert m is not None
            m.role = OrganizationRole.VIEWER
            await db.commit()
        return ConnectionTestResult(ok=True, message_nb="OK", message_en="OK")

    monkeypatch.setattr(koblinger_sync, "test_connection_live", _demote_during_verify)
    res2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe Demoted",
            "auth_mode": "api_key",
            "credentials": {"api_key": "rk_test_pass2_2"},
            "verify_connection": True,
        },
    )
    assert res2.status_code == 403, res2.text

    # 1c. Mandatory 2FA enabled during verify_connection HTTP I/O -> 403, 0 connections saved.
    cid3, _ = _make_company(client, email="p2-create-2fa@example.no", orgnr="910000322")

    async def _enable_2fa_during_verify(**_kwargs: Any) -> ConnectionTestResult:
        async with sessions() as db:
            db.add(
                CompanySecurityPolicy(
                    company_id=cid3,
                    require_2fa_all=True,
                )
            )
            await db.commit()
        return ConnectionTestResult(ok=True, message_nb="OK", message_en="OK")

    monkeypatch.setattr(koblinger_sync, "test_connection_live", _enable_2fa_during_verify)
    res3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid3}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe 2FA",
            "auth_mode": "api_key",
            "credentials": {"api_key": "rk_test_pass2_3"},
            "verify_connection": True,
        },
    )
    assert res3.status_code == 403, res3.text

    async def _count(company_id: int) -> int:
        async with sessions() as db:
            return len(
                list(
                    await db.scalars(
                        select(CommerceConnection).where(
                            CommerceConnection.company_id == company_id
                        )
                    )
                )
            )

    assert asyncio.run(_count(cid1)) == 0
    assert asyncio.run(_count(cid2)) == 0
    assert asyncio.run(_count(cid3)) == 0


def test_test_connection_and_sync_recheck_caller_session_role_and_agent_key_after_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _sessions(client)
    day = date(2026, 3, 12)

    # 1. test_company_connection refuses returning metadata if session is revoked mid-I/O.
    cid_t, uid_t = _make_company(client, email="p2-test-toctou@example.no", orgnr="910000330")
    created_t = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_t}/koblinger",
        json={
            "provider": "shopify",
            "display_name": "Shop Test",
            "auth_mode": "api_key",
            "credentials": {"access_token": "shpat_test_p2"},
            "config": {"shop_domain": "p2test.myshopify.com", "sync_mode": "daily_orders"},
        },
    )
    assert created_t.status_code == 201, created_t.text
    conn_t = int(created_t.json()["connection"]["id"])

    async def _revoke_during_test(_req: httpx.Request) -> httpx.Response:
        async with sessions() as db:
            for s in await db.scalars(select(UserSession).where(UserSession.user_id == uid_t)):
                s.revoked_at = utc_now()
            await db.commit()
        return httpx.Response(200, json={"shop": {"name": "Secret Shop", "currency": "NOK"}})

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_revoke_during_test)),
    )
    test_res = write(client, "POST", f"/api/v1/companies/{cid_t}/koblinger/{conn_t}/test")
    assert test_res.status_code == 401, test_res.text

    # 2. sync_company_connection refuses staging/auto-booking if AgentKey is revoked mid-I/O.
    cid_s, _ = _make_company(client, email="p2-sync-key@example.no", orgnr="910000349")
    created_s = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_s}/koblinger",
        json={
            "provider": "shopify",
            "display_name": "Shop Sync",
            "auth_mode": "api_key",
            "credentials": {"access_token": "shpat_sync_p2"},
            "config": {"shop_domain": "p2sync.myshopify.com", "sync_mode": "daily_orders"},
            "auto_post": True,
        },
    )
    assert created_s.status_code == 201, created_s.text
    conn_s = int(created_s.json()["connection"]["id"])
    agent_token, key_id = _issue_agent_access_token(client, cid_s)

    async def _revoke_key_during_sync(_req: httpx.Request) -> httpx.Response:
        async with sessions() as db:
            ak = await db.get(AgentKey, key_id)
            assert ak is not None
            ak.revoked_at = utc_now()
            await db.commit()
        return httpx.Response(200, json={"orders": [_shopify_order_payload(day)]})

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_revoke_key_during_sync)),
    )
    sync_res = client.post(
        f"/api/v1/companies/{cid_s}/koblinger/{conn_s}/synkroniser",
        headers={"Authorization": f"Bearer {agent_token}"},
        json={"since": day.isoformat(), "until": day.isoformat()},
    )
    assert sync_res.status_code == 400, sync_res.text
    assert sync_res.json()["code"] == "agent_key_stopped"

    async def _event_count() -> int:
        async with sessions() as db:
            return len(
                list(
                    await db.scalars(
                        select(CommerceEvent).where(CommerceEvent.connection_id == conn_s)
                    )
                )
            )

    assert asyncio.run(_event_count()) == 0


def test_bank_sync_cleans_up_blobs_when_post_io_verify_fails(client: TestClient) -> None:
    cid, _ = _make_company(client, email="p2-bank-verify@example.no", orgnr="910000357")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            conn = CommerceConnection(
                company_id=cid,
                public_id="p2-bank-verify-conn",
                provider="folio",
                display_name="Folio",
                status="active",
                auth_mode="api_key",
                auto_post=False,
            )
            db.add(conn)
            await db.commit()
            conn_id = conn.id

        storage = _MemStorage()
        fetched = [
            bank_connection_sync.BankAccountFetch(
                account=BankFeedAccount(
                    account_number=ACCOUNT_1,
                    external_id=ACCOUNT_1,
                    name="Driftskonto",
                    currency="NOK",
                ),
                batch=BankFeedBatch(
                    booked=(
                        BankFeedTransaction(
                            id="tx-p2-1",
                            booking_date=date(2026, 3, 15),
                            value_date=date(2026, 3, 15),
                            amount=D("150.00"),
                            direction=CashFlowDirection.INN,
                            currency="NOK",
                            raw={"id": "tx-p2-1"},
                        ),
                    )
                ),
                balance=None,
            )
        ]

        async def _deny() -> None:
            raise ConnectorAuthError("ikke innlogget")

        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn_live = await db.get(CommerceConnection, conn_id)
            assert comp is not None and conn_live is not None
            with pytest.raises(ConnectorAuthError):
                await bank_connection_sync.store_bank_accounts(
                    db,
                    fetched,
                    company=comp,
                    connection=conn_live,
                    adapter=FolioAdapter(),
                    config={},
                    since=date(2026, 3, 10),
                    until=date(2026, 3, 15),
                    storage=cast(Any, storage),
                    post_io_verify=_deny,
                )
        assert len(storage.deleted) == 1
        assert not storage.blobs

    asyncio.run(_run())


# --- 2. OAuth callback post-I/O live session + 2FA + generic HPP + code sanitization ------


def test_oauth_callback_rechecks_session_and_2fa_and_rejects_hpp(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions = _sessions(client)
    oauth_settings = Settings(
        sumup_client_id="su-p2-cid",
        sumup_client_secret=SecretStr("su-p2-csec"),
    )
    monkeypatch.setattr("myntos.api.v1.koblinger.oauth.get_settings", lambda: oauth_settings)

    # 2a. Generic HPP (duplicate code or state) rejected for SumUp.
    cid_hpp, _ = _make_company(client, email="p2-oauth-hpp@example.no", orgnr="910000365")
    start_hpp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_hpp}/koblinger/oauth/sumup/start",
        json={"display_name": "SumUp HPP"},
    )
    assert start_hpp.status_code == 200, start_hpp.text
    st_hpp = httpx.URL(start_hpp.json()["authorize_url"]).params["state"]
    cb_hpp = client.get(
        f"/api/v1/koblinger/oauth/callback?code=a&code=b&state={st_hpp}",
        follow_redirects=False,
    )
    assert cb_hpp.status_code == 302
    assert "kobling_status=feil" in cb_hpp.headers["location"]

    # Control characters in code rejected before hitting provider.
    cb_ctrl = client.get(
        f"/api/v1/koblinger/oauth/callback?code=abc%00def&state={st_hpp}",
        follow_redirects=False,
    )
    assert cb_ctrl.status_code == 302
    assert "kobling_status=feil" in cb_ctrl.headers["location"]

    # 2b. Session revoked mid-token-exchange -> redirected to feil, 0 connections created.
    cid_s, uid_s = _make_company(client, email="p2-oauth-sess@example.no", orgnr="910000373")
    start_s = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_s}/koblinger/oauth/sumup/start",
        json={"display_name": "SumUp SessionRace"},
    )
    assert start_s.status_code == 200, start_s.text
    st_s = httpx.URL(start_s.json()["authorize_url"]).params["state"]

    async def _exchange_and_revoke_session(_req: httpx.Request) -> httpx.Response:
        async with sessions() as db:
            for s in await db.scalars(select(UserSession).where(UserSession.user_id == uid_s)):
                s.revoked_at = utc_now()
            await db.commit()
        return httpx.Response(200, json={"access_token": "su-tok-revoked", "expires_in": 3600})

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_exchange_and_revoke_session)),
    )
    cb_s = client.get(
        "/api/v1/koblinger/oauth/callback",
        params={"code": "ok-code-1", "state": st_s},
        follow_redirects=False,
    )
    assert cb_s.status_code == 302
    assert "kobling_status=feil" in cb_s.headers["location"]

    # 2c. Mandatory 2FA enabled mid-token-exchange -> redirected to feil, 0 connections created.
    cid_2fa, _ = _make_company(client, email="p2-oauth-2fa@example.no", orgnr="910000381")
    start_2fa = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_2fa}/koblinger/oauth/sumup/start",
        json={"display_name": "SumUp 2FA"},
    )
    assert start_2fa.status_code == 200, start_2fa.text
    st_2fa = httpx.URL(start_2fa.json()["authorize_url"]).params["state"]

    async def _exchange_and_enable_2fa(_req: httpx.Request) -> httpx.Response:
        async with sessions() as db:
            db.add(
                CompanySecurityPolicy(
                    company_id=cid_2fa,
                    require_2fa_all=True,
                )
            )
            await db.commit()
        return httpx.Response(200, json={"access_token": "su-tok-2fa", "expires_in": 3600})

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_exchange_and_enable_2fa)),
    )
    cb_2fa = client.get(
        "/api/v1/koblinger/oauth/callback",
        params={"code": "ok-code-2", "state": st_2fa},
        follow_redirects=False,
    )
    assert cb_2fa.status_code == 302
    assert "kobling_status=feil" in cb_2fa.headers["location"]

    async def _count(company_id: int) -> int:
        async with sessions() as db:
            return len(
                list(
                    await db.scalars(
                        select(CommerceConnection).where(
                            CommerceConnection.company_id == company_id
                        )
                    )
                )
            )

    assert asyncio.run(_count(cid_s)) == 0
    assert asyncio.run(_count(cid_2fa)) == 0


# --- 3. OAuth refresh CAS protection, pause preservation & webhook locking ----------------


def test_oauth_refresh_cas_does_not_clobber_newer_creds_and_auth_err_preserves_paused(
    client: TestClient,
) -> None:
    cid, _ = _make_company(client, email="p2-oauth-cas@example.no", orgnr="910000403")
    sessions = _sessions(client)

    async def _run() -> None:
        initial_json = json.dumps({"api_key": "tok-old", "refresh_token": "rt-old"})
        newer_json = json.dumps({"api_key": "tok-newer", "refresh_token": "rt-newer"})
        async with sessions() as db:
            conn = CommerceConnection(
                company_id=cid,
                public_id="p2-cas-conn",
                provider="sumup",
                display_name="SumUp CAS",
                status="active",
                auth_mode=AuthMode.OAUTH2.value,
                credentials_encrypted=newer_json,
                config_json={},
            )
            db.add(conn)
            await db.commit()
            conn_id = conn.id

        # Stale worker passes expected_creds_raw=initial_json -> must NOT clobber newer_json.
        async with sessions() as db:
            stale_conn = await db.get(CommerceConnection, conn_id)
            assert stale_conn is not None
            effective = await persist_refreshed_credentials(
                db,
                stale_conn,
                {"api_key": "tok-stale", "refresh_token": "rt-stale"},
                expected_creds_raw=initial_json,
            )
            assert effective == {"api_key": "tok-newer", "refresh_token": "rt-newer"}

        async with sessions() as db_check:
            reloaded = await db_check.get(CommerceConnection, conn_id)
            assert reloaded is not None
            assert koblinger_service.parse_stored_credentials(reloaded) == {
                "api_key": "tok-newer",
                "refresh_token": "rt-newer",
            }

            # Reject control chars in refreshed credentials.
            with pytest.raises(ConnectorAuthError):
                await persist_refreshed_credentials(
                    db_check,
                    reloaded,
                    {"api_key": "tok-bad\r\nX-Inject: 1"},
                    expected_creds_raw=newer_json,
                )

            # record_connection_auth_error must never overwrite status='paused' with 'error'.
            reloaded.status = "paused"
            await db_check.commit()
            await record_connection_auth_error(
                db_check,
                reloaded,
                initial_creds_raw=newer_json,
                error_message="auth failed",
            )

        async with sessions() as db_check2:
            final_conn = await db_check2.get(CommerceConnection, conn_id)
            assert final_conn is not None
            assert final_conn.status == "paused"

    asyncio.run(_run())


def test_webhook_rejects_nul_public_id_and_locks_polling_connection(client: TestClient) -> None:
    cid, _ = _make_company(client, email="p2-wh-lock@example.no", orgnr="910000411")
    sessions = _sessions(client)

    # NUL byte or overlong public_id returns 404 without hitting PostgreSQL.
    res_nul = client.post(
        "/api/v1/webhooks/koblinger/abc%00def",
        content=b"{}",
        headers={"Content-Type": "application/json"},
    )
    assert res_nul.status_code == 404

    async def _run() -> None:
        async with sessions() as db:
            with pytest.raises(ConnectionNotFoundError):
                await koblinger_sync.process_inbound_webhook(
                    db, public_id="abc\x00def", headers={}, raw_body=b"{}"
                )
            with pytest.raises(ConnectionNotFoundError):
                await koblinger_sync.process_inbound_webhook(
                    db, public_id="x" * 60, headers={}, raw_body=b"{}"
                )

        # Polling provider (Stripe) webhook must also observe concurrent pause before ingest.
        secret = "whsec_p2_stripe_lock_secret_123"
        async with sessions() as db:
            conn = CommerceConnection(
                company_id=cid,
                public_id="p2-stripe-wh-lock",
                provider="stripe",
                display_name="Stripe WH",
                status="active",
                auth_mode="api_key",
                credentials_encrypted=json.dumps({"api_key": "rk_test_123"}),
                webhook_secret_encrypted=secret,
                config_json={},
            )
            db.add(conn)
            await db.commit()
            conn_id = conn.id

        ts = int(time.time())
        body = json.dumps(
            {
                "type": "payout.paid",
                "data": {"object": {"id": "po_p2_1", "amount": 5000, "currency": "nok"}},
            }
        ).encode()
        sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()

        # Verify valid Stripe webhook succeeds under lock when active.
        async with sessions() as db:
            out = await koblinger_sync.process_inbound_webhook(
                db,
                public_id="p2-stripe-wh-lock",
                headers={"stripe-signature": f"t={ts},v1={sig}"},
                raw_body=body,
            )
            assert out.created_count == 1
            await db.commit()

        # Verify process_inbound_webhook unconditionally locks Company -> CommerceConnection
        # BEFORE ingest_canonical_events even for polling-capable providers (Stripe/Shopify/Woo).
        import inspect

        wh_src = inspect.getsource(koblinger_sync.process_inbound_webhook)
        lock_pos = wh_src.index(".with_for_update()")
        ingest_pos = wh_src.index("ingest_canonical_events(")
        assert lock_pos < ingest_pos
        assert "if not adapter.manifest.supports_polling:" not in wh_src[:ingest_pos]

        # Rotate secret -> old signature rejected with 401.
        async with sessions() as db:
            c = await db.get(CommerceConnection, conn_id)
            assert c is not None
            c.webhook_secret_encrypted = "whsec_rotated_p2_secret_999"
            await db.commit()
            with pytest.raises(ConnectorAuthError):
                await koblinger_sync.process_inbound_webhook(
                    db,
                    public_id="p2-stripe-wh-lock",
                    headers={"stripe-signature": f"t={ts},v1={sig}"},
                    raw_body=body,
                )

    asyncio.run(_run())


# --- 4. Timestamp DoS, SumUp scheme bypass, URL traversal, ISO overflow, Shopify shapes ---


@pytest.mark.asyncio
async def test_webhook_timestamp_dos_sumup_scheme_url_and_shopify_shapes() -> None:
    huge_digits = "9" * 5000
    secret = "whsec_test_p2_dos_secret_1234"

    # Stripe >4300-digit timestamp and duplicate t= raise ConnectorAuthError (401), not 500.
    stripe = StripeAdapter()
    for bad_sig in (f"t={huge_digits},v1=deadbeef", "t=1700000000,t=1700000001,v1=deadbeef"):
        with pytest.raises(ConnectorAuthError):
            stripe.verify_and_parse_webhook(
                headers={"stripe-signature": bad_sig},
                raw_body=b"{}",
                webhook_secret=secret,
                credentials={},
                config={},
            )

    # Generic webhook >4300-digit X-Myntos-Timestamp raises ConnectorAuthError (401), not 500.
    generic = GenericWebhookAdapter()
    with pytest.raises(ConnectorAuthError):
        generic.verify_and_parse_webhook(
            headers={"x-myntos-signature": "sha256=deadbeef", "x-myntos-timestamp": huge_digits},
            raw_body=b"{}",
            webhook_secret=secret,
            credentials={},
            config={},
        )

    # SumUp rejects uppercase scheme and scheme-relative evil pagination links.
    for bad_href in ("HTTPS://evil.example/v0.1/me?page=2", "//evil.example/v0.1/me?page=2"):
        with pytest.raises(ConnectorSyncError):
            _extract_sumup_next_params([{"rel": "next", "href": bad_href}])
    assert _extract_sumup_next_params([{"rel": "next", "href": "?page=2#frag"}]) == [("page", "2")]

    # validate_external_https_url rejects "." segments and percent-encoded traversal.
    for bad_url in (
        "https://shop.example.no/./app",
        "https://shop.example.no/%2e%2e/admin",
        "https://shop.example.no/a%2fb",
        "https://shop.example.no/a%5cb",
        "https://shop.example.no/a%00b",
    ):
        with pytest.raises(InvalidConnectorConfigError):
            validate_external_https_url(bad_url, label="Butikk")

    # Extreme ISO timestamp overflow normalizes to ValueError instead of OverflowError.
    with pytest.raises(ValueError):
        to_oslo_date("9999-12-31T23:59:59+00:00")

    # Shopify fetch_events tolerates non-list truthy refunds on updated_orders.
    shopify = ShopifyAdapter()
    bad_order = {
        **_shopify_order_payload(date(2026, 3, 1)),
        "refunds": 123,
    }

    def _shopify_handler(req: httpx.Request) -> httpx.Response:
        if "updated_at_min" in str(req.url):
            return httpx.Response(200, json={"orders": [bad_order]})
        return httpx.Response(200, json={"orders": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_shopify_handler)) as hc:
        with pytest.raises(ValueError):
            await shopify.fetch_events(
                credentials={"access_token": "shpat_123"},
                config={"shop_domain": "demo.myshopify.com", "sync_mode": "daily_orders"},
                since=date(2026, 3, 5),
                until=date(2026, 3, 6),
                http_client=hc,
            )


# --- 5. PostgreSQL int32 bounds, NUL bytes, Numeric(14, 2) & tiny-exponent bomb -----------


def test_int32_bounds_nul_bytes_numeric_overflow_and_vat_exponent_bomb(
    client: TestClient,
) -> None:
    cid, _ = _make_company(client, email="p2-bounds@example.no", orgnr="910000438")
    sessions = _sessions(client)
    overflow_id = 2_147_483_648

    # 5a. Out-of-range int32 path/query/body IDs return 422 cleanly.
    del_ovf = write(client, "DELETE", f"/api/v1/companies/{cid}/koblinger/{overflow_id}")
    assert del_ovf.status_code == 422
    get_ovf = client.get(f"/api/v1/companies/{cid}/koblinger/hendelser/{overflow_id}")
    assert get_ovf.status_code == 422
    assert (
        client.get(
            f"/api/v1/companies/{cid}/koblinger/hendelser",
            params={"connection_id": overflow_id},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/hendelser/bokfor-alle",
            json={"connection_id": overflow_id},
        ).status_code
        == 422
    )

    # Service-layer int32 & NUL guards protect direct Python callers too.
    async def _check_service_guards() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            with pytest.raises(ConnectionNotFoundError):
                await koblinger_service.get_connection(db, comp, overflow_id)
            with pytest.raises(ConnectorEventNotFoundError):
                await koblinger_service.get_event(db, company=comp, event_id=overflow_id)
            evs, _ = await koblinger_service.list_events(
                db, company=comp, status_filter="pending\x00", provider="stripe\x00"
            )
            assert evs == []

    asyncio.run(_check_service_guards())

    # 5b. NUL bytes rejected in connection create, OAuth start, and booking overrides.
    bad_conn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "generic_webhook",
            "display_name": "Evil\x00Shop",
            "auth_mode": "webhook",
        },
    )
    assert bad_conn.status_code == 422, bad_conn.text

    bad_oauth = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/oauth/sumup/start",
        json={"display_name": "Bad\x00Name"},
    )
    assert bad_oauth.status_code == 422, bad_oauth.text

    # 5c. GenericWebhookAdapter quantizes tiny-exponent vat_rate_pct in O(1) memory & rejects NUL.
    generic = GenericWebhookAdapter()
    secret = "whsec_p2_generic_secret_12345"
    tiny_exp_body = json.dumps(
        {
            "external_event_id": "exp-1",
            "kind": "daily_sales",
            "event_date": "2026-03-10",
            "sales_lines": [{"gross_amount": "100.00", "vat_rate_pct": "1e-5000000"}],
        }
    ).encode()
    sig1 = "sha256=" + hmac.new(secret.encode(), tiny_exp_body, hashlib.sha256).hexdigest()
    evs = generic.verify_and_parse_webhook(
        headers={"x-myntos-signature": sig1},
        raw_body=tiny_exp_body,
        webhook_secret=secret,
        credentials={},
        config={},
    )
    assert len(evs) == 1
    assert evs[0].sales_lines[0].vat_rate_pct == D("0.00")
    serialized = serialize_canonical_event(evs[0])
    assert serialized["sales_lines"][0]["vat_rate_pct"] == "0"

    # map_vat_rate_to_tax_code handles NaN/Inf/huge rates safely without crashing.
    code_nan, rev_nan, _ = map_vat_rate_to_tax_code(D("NaN"), vat_registered=True)
    assert code_nan is None and rev_nan is True

    # Generic webhook rejects NUL byte in text fields.
    nul_body = json.dumps(
        {
            "external_event_id": "nul-1",
            "kind": "daily_sales",
            "event_date": "2026-03-10",
            "description": "hello\u0000world",
            "sales_lines": [{"gross_amount": "100.00", "vat_rate_pct": 25}],
        }
    ).encode()
    sig2 = "sha256=" + hmac.new(secret.encode(), nul_body, hashlib.sha256).hexdigest()
    with pytest.raises(InvalidConnectorConfigError):
        generic.verify_and_parse_webhook(
            headers={"x-myntos-signature": sig2},
            raw_body=nul_body,
            webhook_secret=secret,
            credentials={},
            config={},
        )

    # 5d. validate_canonical_event_bounds rejects summed sales_lines overflow & NUL in metadata.
    overflow_lines_ev = CanonicalCommerceEvent(
        external_event_id="ovf-lines-1",
        kind=EventKind.DAILY_SALES,
        provider="generic_webhook",
        event_date=date(2026, 3, 10),
        reference="OVF-1",
        description="Line overflow",
        currency="NOK",
        gross_sales=D("100.00"),
        refunds=D("0.00"),
        fees=D("0.00"),
        net_amount=D("100.00"),
        transaction_count=1,
        sales_lines=(
            CanonicalSaleLine(gross_amount=D("600000000000.00"), vat_rate_pct=D("25")),
            CanonicalSaleLine(gross_amount=D("600000000000.00"), vat_rate_pct=D("25")),
        ),
        payment_lines=(CanonicalPaymentLine(method="bankkort", amount=D("100.00")),),
    )
    with pytest.raises(InvalidConnectorConfigError):
        validate_canonical_event_bounds(overflow_lines_ev)

    nul_meta_ev = CanonicalCommerceEvent(
        external_event_id="nul-meta-1",
        kind=EventKind.DAILY_SALES,
        provider="generic_webhook",
        event_date=date(2026, 3, 10),
        reference="NUL-1",
        description="Clean",
        currency="NOK",
        gross_sales=D("100.00"),
        refunds=D("0.00"),
        fees=D("0.00"),
        net_amount=D("100.00"),
        transaction_count=1,
        sales_lines=(CanonicalSaleLine(gross_amount=D("100.00"), vat_rate_pct=D("25")),),
        payment_lines=(CanonicalPaymentLine(method="bankkort", amount=D("100.00")),),
        raw_metadata={"nested": ["ok", "bad\x00byte"]},
    )
    with pytest.raises(InvalidConnectorConfigError):
        validate_canonical_event_bounds(nul_meta_ev)

    # 5e. Folio text sanitization strips NUL & C0 control chars; decimal parser caps Numeric(14,2).
    assert _clean_text("Kunde\x00 \x07AS") == "Kunde AS"
    with pytest.raises(ConnectorSyncError):
        _parse_decimal("1000000000000.00", field_name="balance")
    with pytest.raises(ConnectorSyncError):
        _parse_decimal("999999999999.999", field_name="balance")

    # 5f. Booking overrides reject NUL bytes in direct domain calls too.
    async def _check_booking_nul() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id="p2-book-nul",
                provider="generic_webhook",
                display_name="WH",
                status="active",
                auth_mode="webhook",
                config_json={},
            )
            db.add(conn)
            await db.flush()
            ev = CommerceEvent(
                company_id=cid,
                connection_id=conn.id,
                provider="generic_webhook",
                external_event_id="p2-bn-1",
                event_kind="daily_sales",
                event_date=date.today() - timedelta(days=2),
                reference="P2-1",
                description="Test",
                currency="NOK",
                gross_sales=D("100.00"),
                refunds=D("0.00"),
                fees=D("0.00"),
                net_amount=D("100.00"),
                canonical_payload=serialize_canonical_event(
                    CanonicalCommerceEvent(
                        external_event_id="p2-bn-1",
                        kind=EventKind.DAILY_SALES,
                        provider="generic_webhook",
                        event_date=date.today() - timedelta(days=2),
                        reference="P2-1",
                        description="Test",
                        currency="NOK",
                        gross_sales=D("100.00"),
                        refunds=D("0.00"),
                        fees=D("0.00"),
                        net_amount=D("100.00"),
                        sales_lines=(
                            CanonicalSaleLine(gross_amount=D("100.00"), vat_rate_pct=D("25")),
                        ),
                        payment_lines=(
                            CanonicalPaymentLine(method="bankkort", amount=D("100.00")),
                        ),
                    )
                ),
            )
            db.add(ev)
            await db.flush()
            with pytest.raises(InvalidConnectorConfigError):
                await koblinger_booking.plan_canonical_voucher(
                    db,
                    comp,
                    ev,
                    config={},
                    overrides=koblinger_booking.BookingOverrides(tax_code_overrides={0: "3\x00"}),
                )

    asyncio.run(_check_booking_nul())
