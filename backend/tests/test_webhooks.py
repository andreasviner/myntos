"""Tests for outbound webhooks: SSRF guard, Fernet sealing, HMAC signing, and permissions."""

from __future__ import annotations

import json
import socket
from typing import Any, cast

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from myntos.api.v1 import webhooks as webhooks_api
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.ssrf import validate_webhook_url, verify_host_addresses_async
from tests.conftest import agent_header, register, write

THIS_YEAR = utc_now().year
ORGNR = "910000004"


def _set_webhook_key(
    monkeypatch: pytest.MonkeyPatch, env_var: str = "WEBHOOK_ENCRYPTION_KEY"
) -> str:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv(env_var, key)
    get_settings.cache_clear()
    return key


def _setup_company(
    client: TestClient, *, email: str = "webhook-owner@example.no", orgnr: str = ORGNR
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Eier Webhook")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Webhook Test AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 10",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    return session, created.json()


# --- Unit tests for strict SSRF guard ------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://hooks.example.com/myntos",
        "javascript:alert(1)",
        "ftp://hooks.example.com/file",
        "https://user:pass@hooks.example.com/myntos",
        "https://token@hooks.example.com/myntos",
        "https://localhost/hook",
        "https://sub.localhost/hook",
        "https://printer.local/hook",
        "https://service.internal/hook",
        "https://metadata/computeMetadata/v1/",
        "https://127.0.0.1/hook",
        "https://127.0.0.2:8443/hook",
        "https://10.0.0.1/hook",
        "https://172.16.5.4/hook",
        "https://192.168.1.50/hook",
        "https://169.254.169.254/latest/meta-data/",
        "https://100.64.0.1/hook",
        "https://0.0.0.0/hook",
        "https://[::1]/hook",
        "https://[fe80::1]/hook",
        "https://[fc00::1]/hook",
        "https://[fd12:3456::1]/hook",
        "https://[::ffff:127.0.0.1]/hook",
        "https://[::ffff:169.254.169.254]/hook",
        "https://0177.0.0.1/hook",
        "https://127.1/hook",
        "https://0x7f.0.0.1/hook",
        "https://hooks.example.com/bad\nheader",
        "https://hooks.example.com/with space",
    ],
)
def test_ssrf_guard_rejects_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(InvalidWebhookUrlError):
        validate_webhook_url(bad_url)


@pytest.mark.parametrize(
    "good_url",
    [
        "https://hooks.example.com/myntos",
        "https://api.customer.no:8443/webhooks/accounting?source=myntos",
        "https://93.184.216.34/webhook",
    ],
)
def test_ssrf_guard_accepts_public_https_urls(good_url: str) -> None:
    assert validate_webhook_url(good_url) == good_url


async def test_ssrf_dns_rebinding_check_blocks_private_resolution() -> None:
    def fake_private_resolver(host: str, port: int) -> list[Any]:
        del host, port
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]

    with pytest.raises(InvalidWebhookUrlError):
        await verify_host_addresses_async(
            "https://rebind.example.com/hook", resolver=fake_private_resolver
        )

    def fake_public_resolver(host: str, port: int) -> list[Any]:
        del host, port
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    await verify_host_addresses_async(
        "https://hooks.example.com/hook", resolver=fake_public_resolver
    )


# --- API tests: encryption, CRUD, HMAC test-ping, rotation, permissions --------------


def test_webhook_creation_fails_closed_without_encryption_key(client: TestClient) -> None:
    _, company = _setup_company(client, email="nokey@example.no")
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/webhooks",
        json={
            "name": "ERP",
            "url": "https://hooks.example.com/myntos",
            "events": ["faktura.utstedt"],
        },
    )
    assert resp.status_code == 503, resp.text
    assert resp.json()["code"] == "webhook_not_available"


def test_webhook_key_fallback_to_totp_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_webhook_key(monkeypatch, "TOTP_ENCRYPTION_KEY")
    _, company = _setup_company(client, email="fallback@example.no")
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/webhooks",
        json={
            "name": "Fallback",
            "url": "https://hooks.example.com/fallback",
            "events": ["bilag.bokfort"],
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["signing_secret"].startswith("whsec_")


def test_webhook_crud_signing_rotation_and_delivery_history(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_webhook_key(monkeypatch)
    _, company = _setup_company(client, email="wh-crud@example.no")
    cid = company["id"]

    # Reject unknown event and private URL via API.
    bad_ev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Bad Event",
            "url": "https://hooks.example.com/hook",
            "events": ["faktura.slettet"],
        },
    )
    assert bad_ev.status_code == 422
    assert bad_ev.json()["code"] == "invalid_webhook_events"

    bad_url = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "SSRF",
            "url": "https://169.254.169.254/latest/meta-data",
            "events": ["faktura.utstedt"],
        },
    )
    assert bad_url.status_code == 422
    assert bad_url.json()["code"] == "invalid_webhook_url"

    # Create valid endpoint; secret shown once.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Nettbutikk",
            "url": "https://hooks.example.com/myntos",
            "events": ["bilag.bokfort", "faktura.utstedt", "faktura.utstedt"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    raw_secret = body["signing_secret"]
    assert raw_secret.startswith("whsec_")
    ep = body["endpoint"]
    wid = ep["id"]
    assert ep["secret_prefix"] == raw_secret[:10]
    assert ep["events"] == ["faktura.utstedt", "bilag.bokfort"]
    assert ep["active"] is True
    assert ep["rotated_at"] is None

    # List endpoint never returns raw secret.
    listed = client.get(f"/api/v1/companies/{cid}/webhooks")
    assert listed.status_code == 200
    assert raw_secret not in listed.text
    assert listed.json()[0]["secret_prefix"] == raw_secret[:10]

    # Send test ping via injected offline httpx.MockTransport and verify HMAC-SHA256!
    captured: list[httpx.Request] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(webhooks_api, "_default_transport", lambda: httpx.MockTransport(ok_handler))

    ping = write(client, "POST", f"/api/v1/companies/{cid}/webhooks/{wid}/test")
    assert ping.status_code == 200, ping.text
    delivery = ping.json()
    assert delivery["status"] == "delivered"
    assert delivery["http_status"] == 200
    assert delivery["attempts"] == 1
    assert delivery["error_code"] is None
    assert delivery["event_type"] == "webhook.test"
    assert delivery["delivered_at"] is not None

    assert len(captured) == 1
    req = captured[0]
    assert req.headers["X-Myntos-Event"] == "webhook.test"
    assert req.headers["X-Myntos-Delivery"] == delivery["event_id"]
    ts = int(req.headers["X-Myntos-Timestamp"])
    sig = req.headers["X-Myntos-Signature"]
    assert sig.startswith("sha256=")
    assert webhook_service.verify_signature(raw_secret, ts, req.content, sig)

    # Strictly non-PII payload metadata only.
    payload_obj = json.loads(req.content.decode("utf-8"))
    assert set(payload_obj.keys()) == {
        "company_id",
        "event_id",
        "event_type",
        "occurred_at",
        "resource_id",
        "resource_type",
    }
    assert payload_obj["company_id"] == cid
    assert "Webhook Test AS" not in req.content.decode("utf-8")

    # Rotate secret: new secret shown once, old secret no longer verifies new ping.
    rotated = write(client, "POST", f"/api/v1/companies/{cid}/webhooks/{wid}/roter")
    assert rotated.status_code == 200, rotated.text
    new_secret = rotated.json()["signing_secret"]
    assert new_secret != raw_secret
    assert new_secret.startswith("whsec_")
    assert rotated.json()["endpoint"]["secret_prefix"] == new_secret[:10]
    assert rotated.json()["endpoint"]["rotated_at"] is not None

    captured.clear()
    ping2 = write(client, "POST", f"/api/v1/companies/{cid}/webhooks/{wid}/test")
    assert ping2.status_code == 200
    req2 = captured[0]
    ts2 = int(req2.headers["X-Myntos-Timestamp"])
    sig2 = req2.headers["X-Myntos-Signature"]
    assert webhook_service.verify_signature(new_secret, ts2, req2.content, sig2)
    assert not webhook_service.verify_signature(raw_secret, ts2, req2.content, sig2)

    # Failed delivery (redirect rejected, 500 error, timeout).
    monkeypatch.setattr(
        webhooks_api,
        "_default_transport",
        lambda: httpx.MockTransport(
            lambda _r: httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
        ),
    )
    redir = write(client, "POST", f"/api/v1/companies/{cid}/webhooks/{wid}/test")
    assert redir.status_code == 200
    assert redir.json()["status"] == "failed"
    assert redir.json()["http_status"] == 302
    assert redir.json()["error_code"] == "redirect_rejected"

    def raise_timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(
        webhooks_api, "_default_transport", lambda: httpx.MockTransport(raise_timeout)
    )
    timed = write(client, "POST", f"/api/v1/companies/{cid}/webhooks/{wid}/test")
    assert timed.status_code == 200
    assert timed.json()["status"] == "failed"
    assert timed.json()["error_code"] == "timeout"

    # Delivery history returns all 4 attempts newest first.
    history = client.get(f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer")
    assert history.status_code == 200
    rows = history.json()
    assert len(rows) == 4
    assert rows[0]["error_code"] == "timeout"
    assert rows[1]["error_code"] == "redirect_rejected"
    assert rows[2]["status"] == "delivered"

    # PATCH updates events and active flag, and DELETE removes endpoint.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/webhooks/{wid}",
        json={"name": "Nettbutikk v2", "events": ["periodelas.endret"], "active": False},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Nettbutikk v2"
    assert patched.json()["events"] == ["periodelas.endret"]
    assert patched.json()["active"] is False

    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/webhooks/{wid}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/companies/{cid}/webhooks").json() == []


def test_webhook_permissions_and_closed_to_agent_and_integration_keys(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_webhook_key(monkeypatch)
    _, company = _setup_company(client, email="wh-perm@example.no")
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Owner hook",
            "url": "https://hooks.example.com/perm",
            "events": ["faktura.utstedt"],
        },
    )
    assert created.status_code == 201
    wid = created.json()["endpoint"]["id"]

    # Invite a member (not admin/owner): 403 permission_denied on all webhook routes.
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "member-wh@example.no", "role": "member"},
    )
    token = inv.json()["invite_url"].split("token=", maxsplit=1)[1]
    member = TestClient(client.app, base_url=str(client.base_url))
    register(member, "member-wh@example.no", full_name="Medlem")
    write(member, "POST", "/api/v1/auth/invitations/accept", json={"token": token})

    for method, url, payload in (
        ("GET", f"/api/v1/companies/{cid}/webhooks", None),
        (
            "POST",
            f"/api/v1/companies/{cid}/webhooks",
            {"name": "X", "url": "https://hooks.example.com/x", "events": ["faktura.utstedt"]},
        ),
        ("PATCH", f"/api/v1/companies/{cid}/webhooks/{wid}", {"active": False}),
        ("DELETE", f"/api/v1/companies/{cid}/webhooks/{wid}", None),
        ("POST", f"/api/v1/companies/{cid}/webhooks/{wid}/roter", None),
        ("POST", f"/api/v1/companies/{cid}/webhooks/{wid}/test", None),
        ("GET", f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer", None),
    ):
        resp = (
            write(member, method, url, json=payload)
            if payload is not None
            else write(member, method, url)
        )
        assert resp.status_code == 403, f"{method} {url} -> {resp.status_code}"
        assert resp.json()["code"] == "permission_denied"

    # Full-scope agent key is refused with 403 not_for_agent_keys on ALL 7 routes.
    agent_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    for method, url, payload in (
        ("GET", f"/api/v1/companies/{cid}/webhooks", None),
        (
            "POST",
            f"/api/v1/companies/{cid}/webhooks",
            {
                "name": "Exfil",
                "url": "https://evil.example.com/steal",
                "events": ["faktura.utstedt"],
            },
        ),
        ("PATCH", f"/api/v1/companies/{cid}/webhooks/{wid}", {"active": False}),
        ("DELETE", f"/api/v1/companies/{cid}/webhooks/{wid}", None),
        ("POST", f"/api/v1/companies/{cid}/webhooks/{wid}/roter", None),
        ("POST", f"/api/v1/companies/{cid}/webhooks/{wid}/test", None),
        ("GET", f"/api/v1/companies/{cid}/webhooks/{wid}/leveringer", None),
    ):
        resp = client.request(method, url, json=payload, headers=agent_hdr)
        assert resp.status_code == 403, f"{method} {url} -> {resp.status_code}"
        assert resp.json()["code"] == "not_for_agent_keys"

    # Server integration key is also refused with 403 not_for_integration_keys.
    ik = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/integrasjonsnokler",
        json={"name": "Shop", "allowed_ips": ["127.0.0.1"], "purpose": "faktura"},
    )
    assert ik.status_code == 201, ik.text
    ik_hdr = {"Authorization": f"Bearer {ik.json()['secret']}"}
    ik_client = TestClient(client.app, base_url=str(client.base_url), client=("127.0.0.1", 50000))
    resp_ik = ik_client.get(f"/api/v1/companies/{cid}/webhooks", headers=ik_hdr)
    assert resp_ik.status_code == 403
    assert resp_ik.json()["code"] == "not_for_integration_keys"


@pytest.mark.asyncio
async def test_dispatch_event_and_dns_rebinding_protection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify service-level dispatch_event filters by company/event/active and blocks rebinding."""
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.domain.webhooks.models import WebhookEndpoint

    _set_webhook_key(monkeypatch)
    _, company = _setup_company(client, email="dispatch@example.no")
    cid = company["id"]

    # Create two endpoints: one subscribed to faktura.utstedt (active), one inactive.
    ep1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Active Hook",
            "url": "https://hooks.example.com/active",
            "events": ["faktura.utstedt"],
        },
    ).json()
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Inactive Hook",
            "url": "https://hooks.example.com/inactive",
            "events": ["faktura.utstedt"],
            "active": False,
        },
    )
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Other Event Hook",
            "url": "https://hooks.example.com/other",
            "events": ["periodelas.endret"],
        },
    )

    app = cast(FastAPI, client.app)
    sessions_factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[
        get_import_sessions
    ]()

    # 1. Dispatch delivers only to the active matching endpoint with valid HMAC signature.
    seen: list[httpx.Request] = []

    def accept(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202)

    async with sessions_factory() as db:
        deliveries = await webhook_service.dispatch_event(
            db,
            company_id=cid,
            event_type="faktura.utstedt",
            resource_type="sales_document",
            resource_id=99,
            deliver_now=True,
            transport=httpx.MockTransport(accept),
        )
        await db.commit()

        assert len(deliveries) == 1
        assert deliveries[0].endpoint_id == ep1["endpoint"]["id"]
        assert deliveries[0].status == "delivered"
        assert deliveries[0].http_status == 202

        # Stored secret in DB is encrypted (never plaintext).
        stored = await db.scalar(
            select(WebhookEndpoint).where(WebhookEndpoint.id == ep1["endpoint"]["id"])
        )
        assert stored is not None
        assert ep1["signing_secret"].encode("utf-8") not in stored.secret_encrypted

    assert len(seen) == 1
    req = seen[0]
    assert req.headers["X-Myntos-Event"] == "faktura.utstedt"
    assert webhook_service.verify_signature(
        ep1["signing_secret"],
        int(req.headers["X-Myntos-Timestamp"]),
        req.content,
        req.headers["X-Myntos-Signature"],
    )

    # 2. DNS rebinding to 127.0.0.1 at delivery time blocks the request before HTTP send!
    called_on_rebind = False

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        nonlocal called_on_rebind
        called_on_rebind = True
        return httpx.Response(200)

    def evil_resolver(host: str, port: int) -> list[Any]:
        del host, port
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

    async with sessions_factory() as db:
        blocked = await webhook_service.dispatch_event(
            db,
            company_id=cid,
            event_type="faktura.utstedt",
            resource_type="sales_document",
            resource_id=100,
            deliver_now=True,
            transport=httpx.MockTransport(fail_if_called),
            resolver=evil_resolver,
        )
        await db.commit()
        assert len(blocked) == 1
        assert blocked[0].status == "failed"
        assert blocked[0].error_code == "ssrf_blocked"
        assert blocked[0].http_status is None

    assert not called_on_rebind


@pytest.mark.asyncio
async def test_webhook_auto_retry_exponential_backoff_and_history_pruning(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Transient errors retry with exponential backoff; permanent errors stop; history trims."""
    from datetime import timedelta

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.core.clock import utc_now
    from myntos.domain.webhooks.models import WebhookDelivery

    _set_webhook_key(monkeypatch)
    _, company = _setup_company(client, email="wh-retry@example.no")
    cid = company["id"]

    ep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Retry Hook",
            "url": "https://hooks.example.com/retry",
            "events": ["faktura.utstedt"],
        },
    ).json()["endpoint"]
    ep_id = int(ep["id"])

    app = cast(FastAPI, client.app)
    sessions_factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[
        get_import_sessions
    ]()

    # 1. Transient 503 -> timeout -> 200 succeeds on attempt 3 with exponential backoff delays.
    async with sessions_factory() as db:
        d_transient = (
            await webhook_service.dispatch_event(
                db,
                company_id=cid,
                event_type="faktura.utstedt",
                resource_type="sales_document",
                resource_id=101,
                deliver_now=False,
            )
        )[0]
        await db.commit()
        transient_id = d_transient.id

    seq = iter([httpx.Response(503), "timeout", httpx.Response(200)])
    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    def flaky_handler(_request: httpx.Request) -> httpx.Response:
        nxt = next(seq)
        if nxt == "timeout":
            raise httpx.ReadTimeout("slow receiver")
        assert isinstance(nxt, httpx.Response)
        return nxt

    await webhook_service.deliver_queued_by_ids(
        sessions_factory,
        [transient_id],
        transport=httpx.MockTransport(flaky_handler),
        max_attempts=4,
        backoff_delays=(1.0, 4.0, 16.0),
        sleep_fn=fake_sleep,
    )
    assert slept == [1.0, 4.0]
    async with sessions_factory() as db:
        row = await db.get(WebhookDelivery, transient_id)
        assert row is not None
        assert row.status == "delivered"
        assert row.attempts == 3
        assert row.http_status == 200
        assert row.delivered_at is not None

    # 2. Persistent 500 stops bounded at max_attempts (status="failed").
    async with sessions_factory() as db:
        d_exhaust = (
            await webhook_service.dispatch_event(
                db,
                company_id=cid,
                event_type="faktura.utstedt",
                resource_type="sales_document",
                resource_id=102,
                deliver_now=False,
            )
        )[0]
        await db.commit()
        exhaust_id = d_exhaust.id

    slept_exhaust: list[float] = []

    async def fake_sleep_exhaust(delay: float) -> None:
        slept_exhaust.append(delay)

    await webhook_service.deliver_queued_by_ids(
        sessions_factory,
        [exhaust_id],
        transport=httpx.MockTransport(lambda _r: httpx.Response(500)),
        max_attempts=4,
        backoff_delays=(1.0, 4.0, 16.0),
        sleep_fn=fake_sleep_exhaust,
    )
    assert slept_exhaust == [1.0, 4.0, 16.0]
    async with sessions_factory() as db:
        row = await db.get(WebhookDelivery, exhaust_id)
        assert row is not None
        assert row.status == "failed"
        assert row.attempts == 4
        assert row.error_code == "http_500"

    # 3. Permanent 400 error is NOT retried automatically (attempts == 1).
    async with sessions_factory() as db:
        d_perm = (
            await webhook_service.dispatch_event(
                db,
                company_id=cid,
                event_type="faktura.utstedt",
                resource_type="sales_document",
                resource_id=103,
                deliver_now=False,
            )
        )[0]
        await db.commit()
        perm_id = d_perm.id

    slept_perm: list[float] = []

    async def fake_sleep_perm(delay: float) -> None:
        slept_perm.append(delay)

    await webhook_service.deliver_queued_by_ids(
        sessions_factory,
        [perm_id],
        transport=httpx.MockTransport(lambda _r: httpx.Response(400)),
        max_attempts=4,
        backoff_delays=(1.0, 4.0, 16.0),
        sleep_fn=fake_sleep_perm,
    )
    assert slept_perm == []
    async with sessions_factory() as db:
        row = await db.get(WebhookDelivery, perm_id)
        assert row is not None
        assert row.status == "failed"
        assert row.attempts == 1
        assert row.error_code == "http_400"

    # 4. History trimming: drops finalized rows > 90 days AND trims per-endpoint overflow,
    # while never deleting actively queued rows.
    now = utc_now()
    async with sessions_factory() as db:
        db.add_all(
            [
                WebhookDelivery(
                    company_id=cid,
                    endpoint_id=ep_id,
                    event_type="faktura.utstedt",
                    event_id="evt-old-95d",
                    payload_json="{}",
                    status="delivered",
                    attempts=1,
                    created_at=now - timedelta(days=95),
                ),
                WebhookDelivery(
                    company_id=cid,
                    endpoint_id=ep_id,
                    event_type="faktura.utstedt",
                    event_id="evt-old-queued",
                    payload_json="{}",
                    status="queued",
                    attempts=0,
                    created_at=now - timedelta(days=95),
                ),
            ]
        )
        for idx in range(5):
            db.add(
                WebhookDelivery(
                    company_id=cid,
                    endpoint_id=ep_id,
                    event_type="faktura.utstedt",
                    event_id=f"evt-recent-{idx}",
                    payload_json="{}",
                    status="delivered",
                    attempts=1,
                    created_at=now - timedelta(minutes=10 - idx),
                )
            )
        await db.commit()

        pruned = await webhook_service.prune_old_deliveries(
            db, retention_days=90, max_per_endpoint=3, now=now
        )
        await db.commit()
        assert pruned >= 5

        remaining = list(
            await db.scalars(
                select(WebhookDelivery)
                .where(WebhookDelivery.endpoint_id == ep_id)
                .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
            )
        )
        remaining_ids = {r.event_id for r in remaining}
        assert "evt-old-95d" not in remaining_ids
        assert "evt-old-queued" in remaining_ids
        finalized_remaining = [r for r in remaining if r.status != "queued"]
        assert len(finalized_remaining) <= 3
