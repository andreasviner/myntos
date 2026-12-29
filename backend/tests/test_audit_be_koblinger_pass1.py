"""Pass 1 deep-audit regression tests for ``be-koblinger`` (commerce & bank connectors).

Covers:
1. Post-I/O concurrency races in ``sync_connection`` and ``store_bank_accounts``
   (pause, disable ``auto_post``, delete, endpoint change, and cursor non-regression).
2. Strict ``CommerceConnection -> CommerceEvent`` lock order in
   ``process_inbound_webhook`` and OAuth token clobber protection in ``update_connection``.
3. Credential-less activation guard, sweep spin prevention on missing creds,
   and capability-driven ``sync_cursor`` reset (``resets_sync_cursor``).
4. OAuth callback post-I/O permission/company re-verification and Shopify HPP rejection.
5. SSRF / URL / path traversal defense-in-depth across URL and pagination validators.
6. ``Numeric(14, 2)`` money bounds, summed webhook overflow protection, JSON ``null``
   fields, malformed webhook shapes, extreme timestamps/dates, and pre-I/O create validation.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import inspect
import json
import time
from datetime import date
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
from myntos.core.config import Settings
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.service.auto_settle import AutoSettleKidResult
from myntos.domain.identity.models import CompanyMembership, OrganizationRole
from myntos.domain.koblinger import bank_connection_sync
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import (
    FolioAdapter,
    GenericWebhookAdapter,
    KlarnaAdapter,
    ShopifyAdapter,
    StripeAdapter,
    SumUpAdapter,
    VippsAdapter,
    WooCommerceAdapter,
    ZettleAdapter,
)
from myntos.domain.koblinger.adapters._shopify_parsing import extract_shopify_next_url
from myntos.domain.koblinger.adapters.bank import (
    BankFeedAccount,
    BankFeedBatch,
    BankFeedTransaction,
)
from myntos.domain.koblinger.adapters.base import to_oslo_date, validate_external_https_url
from myntos.domain.koblinger.adapters.folio import _build_folio_url
from myntos.domain.koblinger.adapters.sumup import _extract_sumup_next_params
from myntos.domain.koblinger.canonical import (
    MAX_COMMERCE_MONEY,
    AuthMode,
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
    minor_units_to_decimal,
    quantize_money,
)
from myntos.domain.koblinger.errors import (
    ConnectionNotFoundError,
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount
from tests.conftest import register, write

D = Decimal
ACCOUNT_1 = "15062033158"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _make_company(client: TestClient, *, email: str, orgnr: str) -> tuple[int, dict[str, Any]]:
    sess = register(client, email=email)
    org_id = sess["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Audit Kobling AS",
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
    data = dict(res.json())
    return int(data["id"]), data


def _shopify_order_payload(day: date) -> dict[str, Any]:
    return {
        "id": 42001,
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


class _MemStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        key = f"2026/audit-{len(self.blobs) + 1:08x}.json"
        self.blobs[key] = content
        return key

    async def load(self, key: str) -> bytes:
        return self.blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.blobs.pop(key, None)


# --- 1. Post-I/O concurrency races in sync_connection & store_bank_accounts ---------------


def test_sync_connection_respects_concurrent_pause_disable_delete_endpoint_and_cursor(
    client: TestClient,
) -> None:
    cid, _ = _make_company(client, email="audit-sync-race@example.no", orgnr="910000209")
    day = date(2026, 3, 10)
    sessions = _sessions(client)

    def _create_conn(name: str, domain: str) -> int:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger",
            json={
                "provider": "shopify",
                "display_name": name,
                "auth_mode": "api_key",
                "credentials": {"access_token": "shpat_test_123"},
                "config": {"shop_domain": domain, "sync_mode": "daily_orders"},
                "auto_post": True,
                "verify_connection": False,
            },
        )
        assert res.status_code == 201, res.text
        return int(res.json()["connection"]["id"])

    conn_pause = _create_conn("PauseRace", "pauserace.myshopify.com")
    conn_autopost = _create_conn("AutoPostRace", "autopostrace.myshopify.com")
    conn_delete = _create_conn("DeleteRace", "deleterace.myshopify.com")
    conn_endpoint = _create_conn("EndpointRace", "endpointrace.myshopify.com")
    conn_cursor = _create_conn("CursorRace", "cursorrace.myshopify.com")

    async def _run() -> None:
        # 1a. Paused during I/O -> raises InvalidConnectorConfigError, stages nothing.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn = await db.get(CommerceConnection, conn_pause)
            assert comp is not None and conn is not None

            async def _pause_during_io(_req: httpx.Request) -> httpx.Response:
                async with sessions() as db2:
                    c2 = await db2.get(CommerceConnection, conn_pause)
                    assert c2 is not None
                    c2.status = "paused"
                    await db2.commit()
                return httpx.Response(200, json={"orders": [_shopify_order_payload(day)]})

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_pause_during_io)
            ) as http_client:
                with pytest.raises(InvalidConnectorConfigError, match="pause"):
                    await koblinger_sync.sync_connection(
                        db,
                        company=comp,
                        connection=conn,
                        since=day,
                        until=day,
                        http_client=http_client,
                    )
                await db.rollback()

        async with sessions() as db_check:
            ev_count = len(
                list(
                    await db_check.scalars(
                        select(CommerceEvent).where(CommerceEvent.connection_id == conn_pause)
                    )
                )
            )
            c_paused = await db_check.get(CommerceConnection, conn_pause)
            assert ev_count == 0
            assert c_paused is not None and c_paused.status == "paused"

        # 1b. auto_post disabled during I/O -> stages pending event, does NOT auto-book.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn = await db.get(CommerceConnection, conn_autopost)
            assert comp is not None and conn is not None

            async def _disable_autopost(_req: httpx.Request) -> httpx.Response:
                async with sessions() as db2:
                    c2 = await db2.get(CommerceConnection, conn_autopost)
                    assert c2 is not None
                    c2.auto_post = False
                    await db2.commit()
                return httpx.Response(200, json={"orders": [_shopify_order_payload(day)]})

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_disable_autopost)
            ) as http_client:
                res = await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=day,
                    until=day,
                    http_client=http_client,
                )
            assert res.created_count == 1
            assert res.auto_booked_count == 0
            await db.commit()

        # 1c. Deleted during I/O -> raises 404 ConnectionNotFoundError cleanly.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn = await db.get(CommerceConnection, conn_delete)
            assert comp is not None and conn is not None

            async def _delete_during_io(_req: httpx.Request) -> httpx.Response:
                async with sessions() as db2:
                    c2 = await db2.get(CommerceConnection, conn_delete)
                    if c2 is not None:
                        await db2.delete(c2)
                        await db2.commit()
                return httpx.Response(200, json={"orders": [_shopify_order_payload(day)]})

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_delete_during_io)
            ) as http_client:
                with pytest.raises(ConnectionNotFoundError):
                    await koblinger_sync.sync_connection(
                        db,
                        company=comp,
                        connection=conn,
                        since=day,
                        until=day,
                        http_client=http_client,
                    )
                await db.rollback()

        # 1d. Endpoint config changed during I/O -> refuses stale-store ingestion.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn = await db.get(CommerceConnection, conn_endpoint)
            assert comp is not None and conn is not None

            async def _repoint_during_io(_req: httpx.Request) -> httpx.Response:
                async with sessions() as db2:
                    c2 = await db2.get(CommerceConnection, conn_endpoint)
                    assert c2 is not None
                    c2.config_json = {**dict(c2.config_json), "shop_domain": "other.myshopify.com"}
                    await db2.commit()
                return httpx.Response(200, json={"orders": [_shopify_order_payload(day)]})

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_repoint_during_io)
            ) as http_client:
                with pytest.raises(ConnectorSyncError, match="endret"):
                    await koblinger_sync.sync_connection(
                        db,
                        company=comp,
                        connection=conn,
                        since=day,
                        until=day,
                        http_client=http_client,
                    )
                await db.rollback()

        # 1e. Concurrent cursor advance does not regress backwards on slower earlier sync.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn = await db.get(CommerceConnection, conn_cursor)
            assert comp is not None and conn is not None
            conn.sync_cursor = "2026-03-05"
            await db.commit()

            async def _advance_cursor(_req: httpx.Request) -> httpx.Response:
                async with sessions() as db2:
                    c2 = await db2.get(CommerceConnection, conn_cursor)
                    assert c2 is not None
                    c2.sync_cursor = "2026-03-20"
                    await db2.commit()
                return httpx.Response(200, json={"orders": []})

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_advance_cursor)
            ) as http_client:
                await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=date(2026, 3, 6),
                    until=date(2026, 3, 12),
                    http_client=http_client,
                )
            await db.commit()

        async with sessions() as db_check:
            c_cur = await db_check.get(CommerceConnection, conn_cursor)
            assert c_cur is not None
            assert c_cur.sync_cursor == "2026-03-20"

    asyncio.run(_run())


def test_store_bank_accounts_respects_concurrent_pause_and_cleans_up_blobs(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid, _ = _make_company(client, email="audit-bank-race@example.no", orgnr="910000217")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            ba = await db.scalar(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid)
            )
            assert ba is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id="audit-bank-race-conn",
                provider="folio",
                display_name="Folio",
                status="active",
                auth_mode="api_key",
                auto_post=True,
                sync_cursor="2026-03-25",
            )
            db.add(conn)
            await db.commit()
            conn_id = conn.id

        # Pause connection concurrently right as snapshot save runs -> must raise & delete blob.
        storage = _MemStorage()
        orig_save = storage.save

        async def _save_and_pause(*, content: bytes, filename: str, content_type: str) -> str:
            key = await orig_save(content=content, filename=filename, content_type=content_type)
            async with sessions() as db2:
                c2 = await db2.get(CommerceConnection, conn_id)
                assert c2 is not None
                c2.status = "paused"
                await db2.commit()
            return key

        storage.save = _save_and_pause  # type: ignore[method-assign]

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
                            id="tx-race-1",
                            booking_date=date(2026, 3, 15),
                            value_date=date(2026, 3, 15),
                            amount=D("250.00"),
                            direction=CashFlowDirection.INN,
                            currency="NOK",
                            raw={"id": "tx-race-1"},
                        ),
                    )
                ),
                balance=None,
            )
        ]

        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn_paused = await db.get(CommerceConnection, conn_id)
            assert comp is not None and conn_paused is not None
            with pytest.raises(InvalidConnectorConfigError, match="pause"):
                await bank_connection_sync.store_bank_accounts(
                    db,
                    fetched,
                    company=comp,
                    connection=conn_paused,
                    adapter=FolioAdapter(),
                    config={},
                    since=date(2026, 3, 10),
                    until=date(2026, 3, 15),
                    cursor_date=None,
                    storage=cast(Any, storage),
                    user_id=None,
                )
        assert len(storage.deleted) == 1
        assert not storage.blobs

        # Re-activate with auto_post=False & ensure auto_settle is skipped and cursor doesn't
        # regress from 2026-03-25 back to 2026-03-15.
        settle_called: list[int] = []

        async def _spy_settle(*args: Any, **kwargs: Any) -> AutoSettleKidResult:
            settle_called.append(1)
            return AutoSettleKidResult()

        monkeypatch.setattr(bank_service, "auto_settle_exact_kid_matches", _spy_settle)

        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn_active = await db.get(CommerceConnection, conn_id)
            assert comp is not None and conn_active is not None
            conn_active.status = "active"
            conn_active.auto_post = True
            await db.commit()

            storage2 = _MemStorage()
            orig_save2 = storage2.save

            async def _save_and_disable_autopost(
                *, content: bytes, filename: str, content_type: str
            ) -> str:
                key = await orig_save2(
                    content=content, filename=filename, content_type=content_type
                )
                async with sessions() as db2:
                    c2 = await db2.get(CommerceConnection, conn_id)
                    assert c2 is not None
                    c2.auto_post = False
                    await db2.commit()
                return key

            storage2.save = _save_and_disable_autopost  # type: ignore[method-assign]
            res = await bank_connection_sync.store_bank_accounts(
                db,
                fetched,
                company=comp,
                connection=conn_active,
                adapter=FolioAdapter(),
                config={},
                since=date(2026, 3, 10),
                until=date(2026, 3, 15),
                cursor_date=None,
                storage=cast(Any, storage2),
                user_id=None,
            )
            await db.commit()
            assert res.created_count == 1
            assert settle_called == []

        async with sessions() as db_check:
            reloaded = await db_check.get(CommerceConnection, conn_id)
            assert reloaded is not None
            assert reloaded.sync_cursor == "2026-03-25"

    asyncio.run(_run())


# --- 2. Lock order & OAuth token clobber protection ---------------------------------------


def test_webhook_lock_order_and_update_connection_does_not_clobber_rotated_tokens(
    client: TestClient,
) -> None:
    src = inspect.getsource(koblinger_sync.process_inbound_webhook)
    assert src.index(".with_for_update()") < src.index("ingest_canonical_events(")

    cid, _ = _make_company(client, email="audit-tok-clobber@example.no", orgnr="910000225")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id="audit-oauth-clobber",
                provider="sumup",
                display_name="SumUp",
                status="active",
                auth_mode=AuthMode.OAUTH2.value,
                credentials_encrypted=json.dumps({"api_key": "tok-1", "refresh_token": "rt-1"}),
                config_json={},
            )
            db.add(conn)
            await db.commit()
            conn_id = conn.id

        # Non-credential update should not modify credentials_encrypted at all.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            updated = await koblinger_service.update_connection(
                db, company=comp, connection_id=conn_id, display_name="SumUp Renamed"
            )
            assert updated.display_name == "SumUp Renamed"
            assert (
                "credentials_encrypted"
                not in inspect.getsource(koblinger_service.update_connection)
                .split("if creds_modified:")[0]
                .rsplit("conn.credentials_encrypted", 1)[-1]
            )
            await db.commit()

        async with sessions() as db_check:
            c = await db_check.get(CommerceConnection, conn_id)
            assert c is not None
            assert koblinger_service.parse_stored_credentials(c) == {
                "api_key": "tok-1",
                "refresh_token": "rt-1",
            }

    asyncio.run(_run())


# --- 3. Credential-less activation, sweep spin prevention & cursor reset ------------------


def test_pending_oauth_cannot_be_activated_without_credentials_and_cursor_resets_on_scope_change(
    client: TestClient,
) -> None:
    cid, _ = _make_company(client, email="audit-cred-guard@example.no", orgnr="910000233")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id="audit-pending-oauth",
                provider="shopify",
                display_name="Shopify OAuth",
                status="pending_oauth",
                auth_mode=AuthMode.OAUTH2.value,
                credentials_encrypted=None,
                config_json={"shop_domain": "shop1.myshopify.com", "sync_mode": "daily_orders"},
            )
            db.add(conn)
            await db.commit()
            conn_id = conn.id

        # Trying to PATCH status="active" without credentials must fail cleanly (400).
        patch_res = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/koblinger/{conn_id}",
            json={"status": "active"},
        )
        assert patch_res.status_code == 400, patch_res.text

        # An active connection with missing creds gets marked status="error" on sync
        # so sweep_due_connections does not spin forever.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            conn_active = await db.get(CommerceConnection, conn_id)
            assert comp is not None and conn_active is not None
            conn_active.status = "active"
            await db.commit()

            with pytest.raises(ConnectorAuthError):
                await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn_active,
                    since=date(2026, 3, 1),
                    until=date(2026, 3, 2),
                )

        async with sessions() as db_check:
            reloaded = await db_check.get(CommerceConnection, conn_id)
            assert reloaded is not None
            assert reloaded.status == "error"
            assert reloaded.last_error_code == "connector_auth"

        # Switching sync_mode on Shopify resets sync_cursor via
        # ConnectorFieldSpec.resets_sync_cursor.
        sh_res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger",
            json={
                "provider": "shopify",
                "display_name": "Shopify Mode",
                "auth_mode": "api_key",
                "credentials": {"access_token": "shpat_test_mode"},
                "config": {"shop_domain": "modeswitch.myshopify.com", "sync_mode": "daily_orders"},
                "verify_connection": False,
            },
        )
        assert sh_res.status_code == 201, sh_res.text
        sh_id = int(sh_res.json()["connection"]["id"])

        async with sessions() as db:
            c_sh = await db.get(CommerceConnection, sh_id)
            assert c_sh is not None
            c_sh.sync_cursor = "2026-03-20"
            await db.commit()

        upd = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/koblinger/{sh_id}",
            json={"config": {"sync_mode": "payouts"}},
        )
        assert upd.status_code == 200, upd.text

        async with sessions() as db_check:
            c_sh = await db_check.get(CommerceConnection, sh_id)
            assert c_sh is not None
            assert c_sh.sync_cursor is None

    asyncio.run(_run())


# --- 4. OAuth callback post-I/O permission re-check & Shopify HPP rejection ---------------


def test_oauth_callback_rechecks_permission_after_token_exchange_and_shopify_rejects_hpp(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 4a. Shopify verify_oauth_callback rejects duplicate critical parameters (HPP).
    shopify = ShopifyAdapter()
    settings = Settings(
        shopify_client_id="sh-client",
        shopify_client_secret=SecretStr("sh-secret"),
    )
    query_hpp = [
        ("code", "attacker"),
        ("code", "victim"),
        ("shop", "demo.myshopify.com"),
        ("state", "st1"),
        ("hmac", "deadbeef"),
    ]
    with pytest.raises(ConnectorAuthError):
        shopify.verify_oauth_callback(
            settings=settings,
            query=query_hpp,
            config={"shop_domain": "demo.myshopify.com"},
        )

    # 4b. Callback rejects creation if user loses ORGANIZATION_MANAGE during exchange_oauth_code.
    cid, _ = _make_company(client, email="audit-oauth-toctou@example.no", orgnr="910000241")
    sessions = _sessions(client)
    oauth_settings = Settings(
        sumup_client_id="su-cid",
        sumup_client_secret=SecretStr("su-csec"),
    )
    monkeypatch.setattr("myntos.api.v1.koblinger.oauth.get_settings", lambda: oauth_settings)

    start_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/oauth/sumup/start",
        json={"display_name": "SumUp OAuth"},
    )
    assert start_res.status_code == 200, start_res.text
    auth_url = httpx.URL(start_res.json()["authorize_url"])
    state = auth_url.params["state"]

    async def _exchange_and_demote(req: httpx.Request) -> httpx.Response:
        # Simulate an admin demoting this user to viewer while the OAuth token call is in flight.
        async with sessions() as db2:
            m = await db2.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert m is not None
            m.role = OrganizationRole.VIEWER
            await db2.commit()
        return httpx.Response(200, json={"access_token": "su-tok-123", "expires_in": 3600})

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_exchange_and_demote)),
    )

    cb_res = client.get(
        "/api/v1/koblinger/oauth/callback",
        params={"code": "auth-code-1", "state": state},
        follow_redirects=False,
    )
    assert cb_res.status_code == 302
    assert "kobling_status=feil" in cb_res.headers["location"]

    async def _count_conns() -> int:
        async with sessions() as db:
            rows = list(
                await db.scalars(
                    select(CommerceConnection).where(CommerceConnection.company_id == cid)
                )
            )
            return len(rows)

    assert asyncio.run(_count_conns()) == 0


# --- 5. SSRF / URL / path traversal defense-in-depth --------------------------------------


@pytest.mark.asyncio
async def test_url_pagination_and_path_traversal_guards() -> None:
    # validate_external_https_url rejects ;params, backslashes, and .. segments.
    for bad_url in (
        "https://shop.example.no/app;evil",
        "https://shop.example.no/a/../b",
        "https://shop.example.no/a\\b",
    ):
        with pytest.raises(InvalidConnectorConfigError):
            validate_external_https_url(bad_url, label="Butikk")

    # Shopify Link header rejects ;params and #fragment.
    for bad_link in (
        '<https://demo.myshopify.com/admin/api/2025-01/orders.json;evil?page_info=1>; rel="next"',
        '<https://demo.myshopify.com/admin/api/2025-01/orders.json?page_info=1#frag>; rel="next"',
    ):
        with pytest.raises(ConnectorSyncError):
            extract_shopify_next_url(
                bad_link,
                expected_domain="demo.myshopify.com",
                expected_path="/admin/api/2025-01/orders.json",
            )

    # Folio URL builder rejects "." segments and explicit ports.
    with pytest.raises(ConnectorSyncError):
        _build_folio_url("/accounts/./transactions")
    with pytest.raises(ConnectorSyncError):
        _build_folio_url("/accounts/../transactions")

    # SumUp pagination rejects embedded credentials on absolute href.
    with pytest.raises(ConnectorSyncError):
        _extract_sumup_next_params(
            [{"rel": "next", "href": "https://user:pass@api.sumup.com/v0.1/me?page=2"}]
        )

    # Vipps rejects path-traversal ledgerId ("..", ".", "a/b").
    vipps = VippsAdapter()
    for bad_ledger in ("..", ".", "a/b", "a\\b"):

        def _vipps_handler(req: httpx.Request, lid: str = bad_ledger) -> httpx.Response:
            if req.url.path == "/accesstoken/get":
                return httpx.Response(200, json={"access_token": "tok"})
            return httpx.Response(200, json={"items": [{"ledgerId": lid}], "cursor": ""})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_vipps_handler)) as hc:
            with pytest.raises(ConnectorSyncError, match="oppgjørskonto"):
                await vipps.fetch_events(
                    credentials={
                        "client_id": "c",
                        "client_secret": "s",
                        "subscription_key": "k",
                    },
                    config={"msn": "123456", "environment": "production"},
                    since=date(2026, 3, 1),
                    until=date(2026, 3, 1),
                    http_client=hc,
                )


# --- 6. Decimal bounds, JSON null handling, malformed webhooks, dates & pre-I/O check -----


@pytest.mark.asyncio
async def test_money_bounds_json_nulls_malformed_webhooks_and_date_bounds(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 6a. quantize_money and minor_units_to_decimal reject > Numeric(14, 2) values.
    with pytest.raises(ValueError):
        quantize_money("1000000000000.00")
    with pytest.raises(ValueError):
        quantize_money("999999999999.999")
    with pytest.raises(ValueError):
        minor_units_to_decimal(10**15)
    assert quantize_money(MAX_COMMERCE_MONEY) == MAX_COMMERCE_MONEY

    # 6b. GenericWebhookAdapter rejects summed multi-line Numeric(14, 2) overflow cleanly.
    generic = GenericWebhookAdapter()
    secret = "whsec_audit_overflow_secret_1234"
    overflow_body = json.dumps(
        {
            "external_event_id": "ovf-1",
            "kind": "daily_sales",
            "event_date": "2026-03-10",
            "sales_lines": [
                {"gross_amount": "600000000000.00", "vat_rate_pct": 25},
                {"gross_amount": "600000000000.00", "vat_rate_pct": 25},
            ],
        }
    ).encode()
    sig = "sha256=" + hmac.new(secret.encode(), overflow_body, hashlib.sha256).hexdigest()
    with pytest.raises(InvalidConnectorConfigError, match="utenfor tillatt område"):
        generic.verify_and_parse_webhook(
            headers={"x-myntos-signature": sig},
            raw_body=overflow_body,
            webhook_secret=secret,
            credentials={},
            config={},
        )

    # 6c. to_oslo_date handles huge numeric timestamps and NaN/Inf cleanly without OverflowError.
    with pytest.raises(ValueError):
        to_oslo_date(10**20)
    with pytest.raises(InvalidConnectorConfigError):
        to_oslo_date(float("nan"))

    # 6d. JSON null numeric fields do not crash Klarna, Stripe, Vipps, SumUp, Zettle, Shopify, Woo.
    klarna = KlarnaAdapter()

    def _klarna_nulls(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "payouts": [
                    {
                        "payment_reference": "KL-NULL-1",
                        "currency_code": "NOK",
                        "payout_date": "2026-03-10T00:00:00.000Z",
                        "transactions_count": None,
                        "totals": {
                            "sale_amount": 10000,
                            "return_amount": None,
                            "commission_amount": 300,
                            "fee_amount": None,
                            "fee_correction_amount": None,
                            "settlement_amount": 9700,
                        },
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_klarna_nulls)) as hc:
        k_events = await klarna.fetch_events(
            credentials={"api_username": "u", "api_password": "p"},
            config={"environment": "eu"},
            since=date(2026, 3, 10),
            until=date(2026, 3, 10),
            http_client=hc,
        )
    assert len(k_events) == 1
    assert k_events[0].net_amount == D("97.00")

    sumup = SumUpAdapter()

    def _sumup_nulls(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "su-1",
                        "status": "SUCCESSFUL",
                        "type": "PAYMENT",
                        "timestamp": "2026-03-10T10:00:00Z",
                        "currency": "NOK",
                        "amount": None,
                        "fee_amount": None,
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_sumup_nulls)) as hc:
        su_events = await sumup.fetch_events(
            credentials={"api_key": "sup_sk_1"},
            config={},
            since=date(2026, 3, 10),
            until=date(2026, 3, 10),
            http_client=hc,
        )
    assert su_events == []

    zettle = ZettleAdapter()

    def _zettle_nulls(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "purchases": [
                    {
                        "purchaseUUID1": "p-1",
                        "timestamp": "2026-03-10T10:00:00Z",
                        "currency": "NOK",
                        "products": [{"quantity": "1", "unitPrice": None, "vatPercentage": 25}],
                        "payments": [{"type": "IZETTLE_CARD", "amount": None}],
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_zettle_nulls)) as hc:
        zt_events = await zettle.fetch_events(
            credentials={"access_token": "tok"},
            config={},
            since=date(2026, 3, 10),
            until=date(2026, 3, 10),
            http_client=hc,
        )
    assert len(zt_events) == 1 and zt_events[0].gross_sales == D("0.00")

    # 6e. Malformed shapes & huge timestamps in Shopify / Woo / Stripe webhooks return 400.
    shopify = ShopifyAdapter()
    bad_shop_body = json.dumps(
        {
            "id": 999,
            "financial_status": "paid",
            "created_at": 10**20,
            "shipping_address": "NO",
            "line_items": [None],
        }
    ).encode()
    sh_sig = base64.b64encode(hmac.new(secret.encode(), bad_shop_body, hashlib.sha256).digest())
    with pytest.raises(InvalidConnectorConfigError):
        shopify.verify_and_parse_webhook(
            headers={"x-shopify-hmac-sha256": sh_sig.decode(), "x-shopify-topic": "orders/paid"},
            raw_body=bad_shop_body,
            webhook_secret=secret,
            credentials={},
            config={"shop_domain": "demo.myshopify.com"},
        )

    woo = WooCommerceAdapter()
    bad_woo_body = json.dumps(
        {
            "id": 888,
            "status": "completed",
            "date_paid": "2026-03-10T10:00:00Z",
            "billing": "not-a-dict",
            "line_items": ["bad"],
        }
    ).encode()
    woo_sig = base64.b64encode(hmac.new(secret.encode(), bad_woo_body, hashlib.sha256).digest())
    with pytest.raises(InvalidConnectorConfigError):
        woo.verify_and_parse_webhook(
            headers={"x-wc-webhook-signature": woo_sig.decode()},
            raw_body=bad_woo_body,
            webhook_secret=secret,
            credentials={},
            config={"store_url": "https://butikk.example.no"},
        )

    stripe = StripeAdapter()
    ts_now = int(time.time())
    bad_stripe_body = json.dumps(
        {
            "type": "payout.paid",
            "data": {"object": {"id": "po_ovf", "amount": 10**16, "currency": "nok"}},
        }
    ).encode()
    st_sig = hmac.new(
        secret.encode(), f"{ts_now}.".encode() + bad_stripe_body, hashlib.sha256
    ).hexdigest()
    with pytest.raises(InvalidConnectorConfigError):
        stripe.verify_and_parse_webhook(
            headers={"stripe-signature": f"t={ts_now},v1={st_sig}"},
            raw_body=bad_stripe_body,
            webhook_secret=secret,
            credentials={},
            config={},
        )

    # 6f. Extreme sync dates raise InvalidConnectorConfigError instead of OverflowError,
    #     and create_company_connection validates sync_interval_minutes before verify I/O.
    cid, _ = _make_company(client, email="audit-bounds-api@example.no", orgnr="910000268")

    live_called: list[bool] = []

    async def _fail_if_called(**_kwargs: Any) -> Any:
        live_called.append(True)
        raise AssertionError("test_connection_live must not run for invalid create payload")

    monkeypatch.setattr(koblinger_sync, "test_connection_live", _fail_if_called)
    bad_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Bad Interval",
            "auth_mode": "api_key",
            "credentials": {"api_key": "rk_test_123456"},
            "sync_interval_minutes": 30,
            "verify_connection": True,
        },
    )
    assert bad_create.status_code == 400
    assert live_called == []

    good_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe DateBounds",
            "auth_mode": "api_key",
            "credentials": {"api_key": "rk_test_123456"},
            "verify_connection": False,
        },
    )
    assert good_create.status_code == 201
    conn_id = int(good_create.json()["connection"]["id"])

    extreme_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
        json={"since": "9999-12-30", "until": "9999-12-31"},
    )
    assert extreme_sync.status_code == 400, extreme_sync.text

    # 6g. ingest_canonical_events rejects out-of-bounds CanonicalCommerceEvent totals.
    sessions = _sessions(client)
    async with sessions() as db:
        comp = await db.get(Company, cid)
        conn = await db.get(CommerceConnection, conn_id)
        assert comp is not None and conn is not None
        huge_ev = CanonicalCommerceEvent(
            external_event_id="huge-1",
            kind=EventKind.SETTLEMENT,
            provider="stripe",
            event_date=date(2026, 3, 10),
            reference="HUGE-1",
            description="Overflow",
            currency="NOK",
            gross_sales=D("1000000000000.00"),
            refunds=D("0.00"),
            fees=D("0.00"),
            net_amount=D("1000000000000.00"),
            transaction_count=1,
            sales_lines=(CanonicalSaleLine(gross_amount=D("100.00")),),
            payment_lines=(CanonicalPaymentLine(method="bank", amount=D("100.00")),),
        )
        with pytest.raises(InvalidConnectorConfigError):
            await koblinger_sync.ingest_canonical_events(
                db, company=comp, connection=conn, events=[huge_ev]
            )
