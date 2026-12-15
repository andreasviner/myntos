"""Regression tests for portal isolation, production CORS hygiene, access-log
redaction, OpenAPI hiding of internal routes, and bounded ZTL webhook reads.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Any

import pytest
from fastapi import BackgroundTasks, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.types import Message

from myntos.api.v1.open_banking_ztl import ztl_webhook
from myntos.core.config import Settings, get_settings
from myntos.core.security import (
    _RedactSensitiveAccessLog,
    is_portal_origin,
    origin_allowed_for_path,
    redact_access_log_value,
    redact_sensitive_access_logs,
)
from myntos.main import create_app
from tests.conftest import (
    TEST_ORIGIN,
    invite_to_company,
    register,
    verify_latest_email,
    write,
)
from tests.test_cashflow_api import create_company

ANSATT_ORIGIN = "https://ansatt.myntos.no"
TIMELISTER_ORIGIN = "https://timelister.myntos.no"


def _enable_separated_portals(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRONTEND_BASE_URL", TEST_ORIGIN)
    monkeypatch.setenv("ANSATT_BASE_URL", ANSATT_ORIGIN)
    monkeypatch.setenv("TIMELISTER_BASE_URL", TIMELISTER_ORIGIN)
    get_settings.cache_clear()


# --- 1. SEC-31: Portal isolation hardening --------------------------------------


def test_sec31_portal_path_regex_blocks_account_security_and_psd2_subpaths() -> None:
    """Portals can call /account/preferences and /agent-keys/{id}, never /account/* or /psd2."""
    cfg = Settings(
        cors_origins=["https://myntos.no"],
        frontend_base_url="https://myntos.no",
        ansatt_base_url=ANSATT_ORIGIN,
        timelister_base_url=TIMELISTER_ORIGIN,
    )

    for portal in (ANSATT_ORIGIN, TIMELISTER_ORIGIN):
        # Allowed portal endpoints
        assert origin_allowed_for_path(portal, "/api/v1/account/preferences", cfg)
        assert origin_allowed_for_path(portal, "/api/v1/companies/1/agent-keys", cfg)
        assert origin_allowed_for_path(portal, "/api/v1/companies/1/agent-keys/42", cfg)

        # Blocked sensitive account & PSD2 subpaths
        for blocked in (
            "/api/v1/companies/1/agent-keys/42/psd2",
            "/api/v1/companies/1/agent-keys/42/other",
            "/api/v1/account/identities",
            "/api/v1/account/identities/google",
            "/api/v1/account/erasure",
            "/api/v1/account/sessions",
            "/api/v1/account/sessions/revoke-others",
            "/api/v1/account/totp",
            "/api/v1/account/totp/setup",
            "/api/v1/account/passkeys",
            "/api/v1/account/devices",
            "/api/v1/account/email",
            "/api/v1/account/switch-to-email",
            "/api/v1/account/notifications/preferences",
        ):
            assert not origin_allowed_for_path(portal, blocked, cfg), f"{portal} reached {blocked}"

    # Primary accounting frontend retains full access.
    assert origin_allowed_for_path(
        "https://myntos.no", "/api/v1/companies/1/agent-keys/42/psd2", cfg
    )
    assert origin_allowed_for_path("https://myntos.no", "/api/v1/account/identities/google", cfg)


def test_is_portal_origin_helper_normalizes_and_distinguishes_primary_origin() -> None:
    """is_portal_origin detects distinct ansatt/timelister origins and ignores primary origin."""
    cfg = Settings(
        cors_origins=["https://myntos.no"],
        frontend_base_url="https://myntos.no",
        ansatt_base_url=ANSATT_ORIGIN,
        timelister_base_url=TIMELISTER_ORIGIN,
    )

    def _req(origin: str | None) -> Request:
        headers = [(b"origin", origin.encode())] if origin is not None else []
        return Request({"type": "http", "headers": headers})

    assert is_portal_origin(_req(ANSATT_ORIGIN), cfg)
    assert is_portal_origin(_req(f"{TIMELISTER_ORIGIN}/"), cfg)
    assert is_portal_origin(_req("HTTPS://ANSATT.MYNTOS.NO"), cfg)
    assert not is_portal_origin(_req("https://myntos.no"), cfg)
    assert not is_portal_origin(_req(None), cfg)

    same_origin_cfg = Settings(
        cors_origins=["https://myntos.no"],
        frontend_base_url="https://myntos.no",
        ansatt_base_url="https://myntos.no",
        timelister_base_url="https://myntos.no",
    )
    assert not is_portal_origin(_req("https://myntos.no"), same_origin_cfg)


def test_portal_invitations_restricted_to_employee_role_for_create_resend_and_revoke(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From timelister portal, only ansatt invitations may be created, resent, or revoked."""
    _enable_separated_portals(monkeypatch)
    session = register(client, email="owner-portal-inv@example.no", full_name="Eier Portal")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Portal Invitasjon AS")
    cid = company["id"]

    # Non-employee invitations created from timelister portal are rejected (nb + en).
    for role in ("owner", "admin", "member", "viewer", "revisor"):
        res_nb = client.post(
            f"/api/v1/companies/{cid}/invitations",
            json={"email": f"{role}@example.no", "role": role},
            headers={"Origin": TIMELISTER_ORIGIN, "Accept-Language": "nb"},
        )
        assert res_nb.status_code == 403, f"role={role}: {res_nb.status_code} {res_nb.text}"
        assert res_nb.json()["code"] == "permission_denied"
        assert "Ansatt" in res_nb.json()["detail"]

    res_en = client.post(
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "admin-en@example.no", "role": "admin"},
        headers={"Origin": TIMELISTER_ORIGIN, "Accept-Language": "en"},
    )
    assert res_en.status_code == 403
    assert "Employee role" in res_en.json()["detail"]

    # Creating, resending, and revoking an employee (ansatt) invitation from timelister works.
    emp_inv = client.post(
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "ansatt-ok@example.no", "role": "ansatt", "portal": "timelister"},
        headers={"Origin": TIMELISTER_ORIGIN},
    )
    assert emp_inv.status_code == 201, emp_inv.text
    emp_inv_id = emp_inv.json()["id"]

    emp_resend = client.post(
        f"/api/v1/companies/{cid}/invitations/{emp_inv_id}/send-again",
        headers={"Origin": TIMELISTER_ORIGIN},
    )
    assert emp_resend.status_code == 200, emp_resend.text

    emp_revoke = client.delete(
        f"/api/v1/companies/{cid}/invitations/{emp_inv_id}",
        headers={"Origin": TIMELISTER_ORIGIN},
    )
    assert emp_revoke.status_code == 204, emp_revoke.text

    # Non-employee invitation created from primary origin cannot be resent or revoked from portal.
    member_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "bokforer@example.no", "role": "member"},
    )
    assert member_inv.status_code == 201, member_inv.text
    member_inv_id = member_inv.json()["id"]

    blocked_resend = client.post(
        f"/api/v1/companies/{cid}/invitations/{member_inv_id}/send-again",
        headers={"Origin": TIMELISTER_ORIGIN, "Accept-Language": "en"},
    )
    assert blocked_resend.status_code == 403
    assert blocked_resend.json()["code"] == "permission_denied"
    assert "Employee role" in blocked_resend.json()["detail"]

    blocked_revoke = client.delete(
        f"/api/v1/companies/{cid}/invitations/{member_inv_id}",
        headers={"Origin": TIMELISTER_ORIGIN},
    )
    assert blocked_revoke.status_code == 403
    assert blocked_revoke.json()["code"] == "permission_denied"

    # The member invitation is still pending and manageable from primary origin.
    still_listed = client.get(f"/api/v1/companies/{cid}/invitations").json()
    assert any(item["id"] == member_inv_id for item in still_listed)
    primary_revoke = write(client, "DELETE", f"/api/v1/companies/{cid}/invitations/{member_inv_id}")
    assert primary_revoke.status_code == 204


def test_portal_agent_key_creation_restricted_to_employees_and_psd2_blocked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owners/admins cannot mint accounting keys from portals; employees retain self-service."""
    _enable_separated_portals(monkeypatch)
    session = register(client, email="owner-portal-key@example.no", full_name="Eier Nøkkel")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Portal Nøkkel AS")
    cid = company["id"]

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )

    # Owner cannot create an accounting-capable agent key from either separated portal.
    for portal in (ANSATT_ORIGIN, TIMELISTER_ORIGIN):
        blocked = client.post(
            f"/api/v1/companies/{cid}/agent-keys",
            json={"name": "Portal Key", "scopes": ["read"]},
            headers={"Origin": portal, "Accept-Language": "en"},
        )
        assert blocked.status_code == 403, f"{portal}: {blocked.status_code} {blocked.text}"
        assert blocked.json()["code"] == "permission_denied"
        assert "accounting access" in blocked.json()["detail"]

    # Owner CAN create a key from the primary accounting origin.
    primary_key = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Hovedapp Key", "scopes": ["read"]},
    )
    assert primary_key.status_code == 201, primary_key.text
    key_id = primary_key.json()["key"]["id"]

    # Enabling PSD2 direct read on that key from a portal origin is blocked.
    for portal in (ANSATT_ORIGIN, TIMELISTER_ORIGIN):
        psd2_blocked = client.put(
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
            json={"allowed": True},
            headers={"Origin": portal},
        )
        assert psd2_blocked.status_code == 403, psd2_blocked.text

    # An employee (ansatt) keeps self-service key creation on both portals.
    emp_token = invite_to_company(client, cid, email="ansatt-key@example.no", role="ansatt")
    emp_client = TestClient(client.app, base_url=str(client.base_url))
    register(emp_client, email="ansatt-key@example.no", full_name="Ansatt Bruker")
    verify_latest_email(emp_client, email="ansatt-key@example.no")
    assert (
        write(
            emp_client, "POST", "/api/v1/auth/invitations/accept", json={"token": emp_token}
        ).status_code
        == 200
    )

    for portal in (ANSATT_ORIGIN, TIMELISTER_ORIGIN):
        emp_key = emp_client.post(
            f"/api/v1/companies/{cid}/agent-keys",
            json={"name": f"Min {portal.split('//')[1]}", "scopes": ["read"]},
            headers={"Origin": portal},
        )
        assert emp_key.status_code == 201, emp_key.text


def test_portal_preferences_blocks_warning_and_psd2_fee_flags_while_allowing_language(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Portals may update preferred_language but never security/fee confirmation flags."""
    _enable_separated_portals(monkeypatch)
    register(client, email="prefs-portal@example.no", full_name="Preferanse Bruker")

    for portal in (ANSATT_ORIGIN, TIMELISTER_ORIGIN):
        # Language update works cleanly from portals.
        lang_ok = client.patch(
            "/api/v1/account/preferences",
            json={"preferred_language": "en"},
            headers={"Origin": portal},
        )
        assert lang_ok.status_code == 200, lang_ok.text
        assert lang_ok.json()["preferred_language"] == "en"

        # Security/fee warning bypass flags are refused with 403.
        for field in ("hide_psd2_payment_fee_confirm", "hide_agent_invite_warning"):
            blocked = client.patch(
                "/api/v1/account/preferences",
                json={field: True},
                headers={"Origin": portal, "Accept-Language": "en"},
            )
            assert blocked.status_code == 403, f"{portal} {field}: {blocked.status_code}"
            assert blocked.json()["code"] == "permission_denied"
            assert "Security and warning preferences" in blocked.json()["detail"]

    # Primary origin still updates both flags cleanly.
    primary_ok = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"hide_psd2_payment_fee_confirm": True, "hide_agent_invite_warning": True},
    )
    assert primary_ok.status_code == 200, primary_ok.text
    assert primary_ok.json()["hide_psd2_payment_fee_confirm"] is True
    assert primary_ok.json()["hide_agent_invite_warning"] is True


# --- 2. Production CORS_ORIGINS sanitization ------------------------------------


def test_production_cors_strips_loopback_and_http_origins_with_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Production all_cors_origins strips plain HTTP and loopback entries and logs a WARNING."""
    base_kwargs: dict[str, Any] = {
        "environment": "production",
        "database_url": "postgresql+asyncpg://prod:secret@db.example.no:5432/myntos",
        "frontend_base_url": "https://myntos.no",
    }

    with caplog.at_level(logging.WARNING, logger="myntos.core.config"):
        settings = Settings(
            **base_kwargs,
            cors_origins=[
                "https://myntos.no",
                "http://localhost:4321",
                "http://127.0.0.1:4321",
                "https://localhost:4321",
                "http://[::1]:4321",
                "http://myntos.no",
            ],
            timelister_base_url="https://timelister.myntos.no",
            ansatt_base_url="http://ansatt.localhost:4322",
        )

    assert settings.all_cors_origins == ["https://myntos.no", "https://timelister.myntos.no"]
    assert any(
        "Stripped" in rec.getMessage() and "localhost" in rec.getMessage() for rec in caplog.records
    )

    # Wildcard '*' still fails closed in production.
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        Settings(**base_kwargs, cors_origins=["*"])

    # Development keeps localhost origins untouched.
    dev = Settings(environment="development", cors_origins=["http://localhost:4321"])
    assert dev.all_cors_origins == ["http://localhost:4321"]


# --- 3. Access-log redaction filter for bearer URL tokens & OAuth params --------


def test_uvicorn_access_log_redaction_filter_scrubs_tokens_and_preserves_normal_routes() -> None:
    """create_app installs one deduplicated redaction filter covering all sensitive URL patterns."""
    create_app()
    create_app()
    access_logger = logging.getLogger("uvicorn.access")
    filters = [f for f in access_logger.filters if isinstance(f, _RedactSensitiveAccessLog)]
    assert len(filters) == 1
    redact_sensitive_access_logs()
    assert len([f for f in access_logger.filters if isinstance(f, _RedactSensitiveAccessLog)]) == 1

    redactor = filters[0]

    def _emit_tuple(path: str) -> str:
        rec = logging.LogRecord(
            name="uvicorn.access",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg='%s - "%s %s HTTP/%s" %d',
            args=("127.0.0.1:54321", "GET", path, "1.1", 200),
            exc_info=None,
        )
        assert redactor.filter(rec) is True
        return rec.getMessage()

    doc_msg = _emit_tuple("/api/v1/vis-dokument/superSecretDocToken123/pdf")
    assert "superSecretDocToken123" not in doc_msg
    assert "/api/v1/vis-dokument/[REDACTED]/pdf" in doc_msg

    cal_msg = _emit_tuple("/api/v1/frister/kalender/superSecretCalFeed999.ics")
    assert "superSecretCalFeed999" not in cal_msg
    assert "/api/v1/frister/kalender/[REDACTED].ics" in cal_msg

    oauth_msg = _emit_tuple(
        "/api/v1/auth/google/callback?code=4/secretAuthCode&state=secretCsrfState&lang=nb"
    )
    assert "secretAuthCode" not in oauth_msg
    assert "secretCsrfState" not in oauth_msg
    assert "code=[REDACTED]&state=[REDACTED]&lang=nb" in oauth_msg

    query_tok_msg = _emit_tuple("/api/v1/invitations?t=shortTok&token=longInviteTok&ok=1")
    assert "shortTok" not in query_tok_msg
    assert "longInviteTok" not in query_tok_msg
    assert "t=[REDACTED]&token=[REDACTED]&ok=1" in query_tok_msg

    # Pre-formatted string messages (no tuple args) are also scrubbed.
    preformatted = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='1.2.3.4 - "GET /api/v1/vis-dokument/rawTok777?t=abc&code=xyz HTTP/1.1" 200',
        args=(),
        exc_info=None,
    )
    assert redactor.filter(preformatted) is True
    assert "rawTok777" not in preformatted.getMessage()
    assert "abc" not in preformatted.getMessage()
    assert "xyz" not in preformatted.getMessage()

    # Normal routes and non-sensitive query params remain untouched.
    normal = "/api/v1/companies/42/faktura?status=utstedt&type=faktura&fra=2026-01-01"
    assert redact_access_log_value(normal) == normal
    assert redact_access_log_value("/api/v1/companies/42/frister/kalender") == (
        "/api/v1/companies/42/frister/kalender"
    )


# --- 4. Internal operator & webhook routes excluded from OpenAPI ----------------


def test_internal_operator_and_server_webhooks_hidden_from_public_openapi() -> None:
    """/drift/* and server-to-server inbound webhooks do not appear in /api/v1/openapi.json."""
    schema = create_app().openapi()
    paths = set(schema["paths"])

    assert not any(path.startswith("/api/v1/drift/") for path in paths)
    for hidden_webhook in (
        "/api/v1/webhooks/ztl",
        "/api/v1/webhooks/ademico",
        "/api/v1/webhooks/inbound-email",
    ):
        assert hidden_webhook not in paths

    # Public developer webhook catalog and company outbound webhook API remain documented.
    assert "/api/v1/webhooks/events" in paths
    assert "/api/v1/companies/{company_id}/webhooks" in paths


# --- 5. Bounded 1 MiB body read on POST /api/v1/webhooks/ztl --------------------


@pytest.mark.asyncio
async def test_ztl_webhook_bounds_body_read_to_1_mib_before_hmac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ztl_webhook rejects >1 MiB bodies (declared or chunked) with HTTP 413 before HMAC."""
    secret = "test-ztl-webhook-secret-2026"
    monkeypatch.setenv("ZTL_WEBHOOK_SIGNING_SECRET", secret)
    get_settings.cache_clear()
    try:
        ts = str(int(time.time()))

        def _make_request(chunks: list[bytes], *, content_length: int | None = None) -> Request:
            headers: list[tuple[bytes, bytes]] = [
                (b"x-ztl-webhook-timestamp", ts.encode()),
                (b"x-ztl-webhook-signature", b"v1=" + b"0" * 64),
            ]
            if content_length is not None:
                headers.append((b"content-length", str(content_length).encode()))
            queue = list(chunks)

            async def receive() -> Message:
                if queue:
                    chunk = queue.pop(0)
                    return {"type": "http.request", "body": chunk, "more_body": bool(queue)}
                return {"type": "http.request", "body": b"", "more_body": False}

            return Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/api/v1/webhooks/ztl",
                    "headers": headers,
                },
                receive=receive,
            )

        # Case A: Declared Content-Length > 1 MiB -> immediate 413 without reading chunks.
        req_declared = _make_request([b"x"], content_length=(1024 * 1024) + 1)
        resp_declared = await ztl_webhook(req_declared, BackgroundTasks(), db=None)  # type: ignore[arg-type]
        assert resp_declared.status_code == 413

        # Case B: Chunked body (no Content-Length) > 1 MiB -> stops streaming and returns 413.
        oversized_chunks = [b"a" * (512 * 1024), b"b" * (512 * 1024), b"c"]
        req_chunked = _make_request(oversized_chunks)
        resp_chunked = await ztl_webhook(req_chunked, BackgroundTasks(), db=None)  # type: ignore[arg-type]
        assert resp_chunked.status_code == 413

        # Case C: Small body reaches HMAC check (returns 401 on wrong sig, never 413).
        small_body = b'{"id":"evt-1","type":"webhook.test"}'
        bad_sig_req = _make_request([small_body], content_length=len(small_body))
        resp_bad_sig = await ztl_webhook(bad_sig_req, BackgroundTasks(), db=None)  # type: ignore[arg-type]
        assert resp_bad_sig.status_code == 401

        # Case D: Valid signature on <= 1 MiB malformed JSON reaches JSON parse (400, not 413).
        bad_json = b"not-json"
        sig = hmac.new(
            secret.encode("utf-8"),
            f"{ts}.".encode() + bad_json,
            hashlib.sha256,
        ).hexdigest()
        valid_sig_req = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/webhooks/ztl",
                "headers": [
                    (b"x-ztl-webhook-timestamp", ts.encode()),
                    (b"x-ztl-webhook-signature", f"v1={sig}".encode()),
                    (b"content-length", str(len(bad_json)).encode()),
                ],
            },
            receive=lambda: _one_chunk(bad_json),
        )
        resp_bad_json = await ztl_webhook(valid_sig_req, BackgroundTasks(), db=None)  # type: ignore[arg-type]
        assert resp_bad_json.status_code == 400
    finally:
        monkeypatch.delenv("ZTL_WEBHOOK_SIGNING_SECRET", raising=False)
        get_settings.cache_clear()


async def _one_chunk(body: bytes) -> Message:
    return {"type": "http.request", "body": body, "more_body": False}
