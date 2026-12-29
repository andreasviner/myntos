"""Regression tests for Pass 8 audit of ``be-core-infra`` (``src/myntos/core``)."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.core import (
    doc_mail,
    doc_mail_reminders,
    field_crypto,
    mail_guard,
    reencrypt_data,
    security,
    turnstile,
    urls,
)
from myntos.core.config import Settings, get_settings
from myntos.domain.identity.errors import TurnstileVerificationError

pytestmark = pytest.mark.usefixtures("test_settings")


# --- 1. turnstile.py: reject lone surrogates & controls without 500 crash -----


@pytest.mark.parametrize(
    "bad_token",
    [
        "\ud800",
        "tok\udfffval",
        "tok\r\nval",
        "tok\x00val",
        "tok\x9bval",
        "tok\u2028val",
        "tok val",
    ],
)
async def test_turnstile_rejects_surrogate_and_control_tokens_without_network_call(
    bad_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"success": True})

    monkeypatch.setattr(
        turnstile, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )
    cfg = Settings(turnstile_site_key="site-k", turnstile_secret_key=SecretStr("sec-k"))

    with pytest.raises(TurnstileVerificationError):
        await turnstile.verify_turnstile(bad_token, settings=cfg)
    assert calls == 0


async def test_turnstile_omits_malformed_remote_ip_instead_of_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_bodies: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(request.content.decode("utf-8"))
        return httpx.Response(200, json={"success": True})

    monkeypatch.setattr(
        turnstile, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    )
    cfg = Settings(turnstile_site_key="site-k", turnstile_secret_key=SecretStr("sec-k"))

    await turnstile.verify_turnstile("valid-tok-1", remote_ip="1.2.3.4\ud800", settings=cfg)
    assert len(seen_bodies) == 1
    assert "remoteip=" not in seen_bodies[0]


# --- 2. mail_guard.py: IDNA trailing-dot equivalents & malformed domains ------


@pytest.mark.parametrize(
    "domain",
    [
        "example.com\u3002",
        "example.com\uff0e",
        "example.com\uff61",
        "example.no\u3002",
        "sub.example.com\u3002",
        "example\u3002com\u3002",
        "127.0.0.1\u3002",
        "[::ffff:127.0.0.1]\u3002",
        "foo..bar.no",
        ".fjord.no",
        "foo.example\u3002\u3002no",
        "foo bar.no",
        "foo\n.no",
        "bad\ud800.no",
    ],
)
def test_mail_guard_blocks_trailing_idna_dots_and_malformed_domains(domain: str) -> None:
    assert mail_guard.is_non_deliverable_domain(domain) is True


async def test_mail_guard_unifies_idna_dot_variants_for_mx_cache_and_suppression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    queried: list[str] = []

    async def _fake_resolve(domain: str) -> bool:
        queried.append(domain)
        return True

    monkeypatch.setattr(mail_guard, "_resolve_domain_deliverable", _fake_resolve)
    try:
        assert await mail_guard.check_domain_deliverable("fjord-regnskap.no\u3002") is True
        assert await mail_guard.check_domain_deliverable("fjord-regnskap\uff0eno\uff61") is True
        assert await mail_guard.check_domain_deliverable("fjord-regnskap.no") is True
        assert queried == ["fjord-regnskap.no"]

        mail_guard.record_recipient_bounce("ola@fjord-regnskap.no")
        assert mail_guard.is_recipient_suppressed("ola@fjord-regnskap.no\u3002") is True
    finally:
        mail_guard.reset_mail_guard()


# --- 3. urls.py / doc_mail_reminders.py / doc_mail.py / security.py surrogates


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://example.com/\ud800",
        "https://example.com/path?t=\udfff",
        "https://exa\ud800mple.com/",
    ],
)
def test_safe_https_url_and_unsubscribe_url_reject_lone_surrogates(bad_url: str) -> None:
    assert urls.safe_https_url(bad_url) is None
    assert doc_mail_reminders._safe_unsubscribe_url(bad_url, environment="production") is None
    assert (
        doc_mail_reminders._safe_unsubscribe_url(
            "http://localhost:8001/unsub?t=\ud800", environment="development"
        )
        is None
    )


async def test_doc_mail_reminders_ignores_surrogate_unsubscribe_url_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    captured: list[Any] = []

    def _capture(message: Any, _cfg: Any) -> None:
        # Force strict UTF-8 MIME serialization as real SMTP/HTTP transports do.
        assert len(message.as_bytes()) > 0
        captured.append(message)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _capture)
    smtp_cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="127.0.0.1",
        eea_doc_mail_smtp_port=2525,
        eea_doc_mail_smtp_from="varsel@myntos.no",
        eea_doc_mail_smtp_use_tls=False,
    )
    try:
        res = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="ola@fjord-regnskap.no",
            subject="MVA-frist",
            text_body="Frist i morgen.",
            list_unsubscribe_url="https://api.myntos.no/unsub?token=\ud800",
            settings=smtp_cfg,
            app_settings=Settings(mail_guard_enabled=False),
        )
        assert res.sent is True
        assert len(captured) == 1
        assert captured[0]["List-Unsubscribe"] is None
        assert captured[0]["List-Unsubscribe-Post"] is None
    finally:
        mail_guard.reset_mail_guard()


async def test_doc_mail_http_rejects_surrogate_in_relay_url() -> None:
    msg = doc_mail.build_document_mime_message(
        sender_email="faktura@myntos.no",
        sender_name="Fjord AS",
        recipient_email="kunde@fjord-regnskap.no",
        subject="Faktura 1",
        text_body="Hei",
    )
    cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_http_url="https://relay.eea.eu/send/\ud800",
        eea_doc_mail_http_api_key=SecretStr("relay-key"),
        eea_doc_mail_http_from="faktura@myntos.no",
    )
    with pytest.raises(RuntimeError, match="invalid EEA HTTP relay URL"):
        await doc_mail._deliver_http(
            message=msg,
            sender_email="faktura@myntos.no",
            recipient_email="kunde@fjord-regnskap.no",
            subject="Faktura 1",
            text_body="Hei",
            html_body=None,
            attachments=(),
            settings=cfg,
        )


def test_security_production_origin_rejects_surrogates_and_logs_safely(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad_surrogate = "https://myntos.no\ud800"
    bad_crlf = "https://evil.no\r\nInjected: log"
    assert security.is_insecure_production_origin(bad_surrogate) is True

    with caplog.at_level(logging.WARNING, logger="myntos.core.config"):
        prod = Settings(
            environment="production",
            database_url="postgresql+asyncpg://prod:secret@db.internal/myntos",
            frontend_base_url="https://myntos.no",
            cors_origins=["https://myntos.no", bad_surrogate, bad_crlf],
        )
    assert prod.all_cors_origins == ["https://myntos.no"]
    messages = [r.getMessage() for r in caplog.records if r.name == "myntos.core.config"]
    assert any("Stripped 2 insecure CORS origin(s)" in msg for msg in messages)
    for msg in messages:
        # Must UTF-8 encode cleanly and contain no raw CR/LF log injection.
        msg.encode("utf-8")
        assert "\r" not in msg and "\n" not in msg


# --- 4. reencrypt_data.py: malformed webhook fallback does not abort run ------


async def test_reencrypt_fields_and_cli_handle_malformed_webhook_key_gracefully(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    valid_data_key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", valid_data_key)
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", "not-a-valid-fernet-key")
    monkeypatch.delenv("WEBHOOK_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("GOVERNMENT_TOKEN_KEY", raising=False)
    monkeypatch.delenv("PAYROLL_PII_ENCRYPTION_KEY", raising=False)
    get_settings.cache_clear()

    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        cipher = field_crypto.resolve_field_cipher()
        assert cipher is not None
        async with sessions() as db:
            with caplog.at_level(logging.WARNING, logger="myntos.core.reencrypt_data"):
                summary = await reencrypt_data.reencrypt_fields(
                    db,
                    cipher=cipher,
                    apply=True,
                    include_payroll_pii=False,
                    include_webhooks=True,
                )
        assert summary.webhooks_scanned == 0
        warn_msgs = [
            r.getMessage() for r in caplog.records if r.name == "myntos.core.reencrypt_data"
        ]
        assert any("Skipping webhook secret re-encryption" in msg for msg in warn_msgs)
        assert all("not-a-valid-fernet-key" not in msg for msg in warn_msgs)
    finally:
        await engine.dispose()
        get_settings.cache_clear()


def test_reencrypt_data_cli_returns_exit_code_2_when_only_webhook_key_is_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATA_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("STORAGE_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("PAYROLL_PII_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("GOVERNMENT_TOKEN_KEY", raising=False)
    monkeypatch.delenv("TOTP_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", "still-invalid")
    get_settings.cache_clear()
    try:
        assert reencrypt_data.main([]) == 2
    finally:
        get_settings.cache_clear()
