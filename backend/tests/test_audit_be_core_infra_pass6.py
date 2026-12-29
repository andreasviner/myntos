"""Regression tests for Pass 6 audit of ``be-core-infra`` (``src/myntos/core``)."""

from __future__ import annotations

import json
import logging
import smtplib
from collections.abc import Sequence
from email.policy import SMTP as SMTP_EMAIL_POLICY
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.types import Message, Receive, Scope, Send

from myntos.core import doc_mail, doc_mail_reminders, mail, mail_guard
from myntos.core.config import Settings
from myntos.core.security import BodySizeLimitMiddleware, read_bounded_body
from myntos.domain.faktura.portal_models import DocumentEmailKind, DocumentEmailStatus

# --- 1. security.py: bounded Content-Length parsing (no int_max_str_digits DoS) ---


@pytest.mark.parametrize(
    "raw_cl",
    [
        b"9" * 4500,
        b"0" * 4500,
        b"1" + (b"0" * 20),
    ],
)
async def test_body_size_limit_rejects_huge_content_length_without_crash(raw_cl: bytes) -> None:
    called = False

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal called
        del scope, receive, send
        called = True

    mw = BodySizeLimitMiddleware(inner, body=1024, upload=2048, large_uploads=())
    sent: list[Message] = []

    async def send(msg: Message) -> None:
        sent.append(msg)

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/test",
        "headers": [(b"content-length", raw_cl)],
    }
    await mw(scope, receive, send)
    assert called is False
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 413
    payload = json.loads(sent[1]["body"].decode("utf-8"))
    assert payload["code"] == "request_too_large"


@pytest.mark.parametrize(
    "raw_cl",
    [
        b"9" * 4500,
        b"0" * 4500,
        b"1" + (b"0" * 20),
    ],
)
async def test_read_bounded_body_rejects_huge_content_length_without_crash(raw_cl: bytes) -> None:
    async def receive() -> Message:
        return {"type": "http.request", "body": b"ok", "more_body": False}

    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/test",
        "headers": [(b"content-length", raw_cl)],
    }
    req = Request(scope, receive)
    assert await read_bounded_body(req, max_bytes=1024) is None


# --- 2. mail.py: zero-PII validation errors (no raw address in chained __cause__) ---


async def test_mail_validate_address_never_leaks_raw_email_via_chained_exc_info(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad_addr = "hemmelignavn:1@fjord.no"
    with pytest.raises(ValueError, match="invalid recipient email address") as exc_info:
        mail._validate_address(bad_addr)
    assert exc_info.value.__cause__ is None

    smtp_settings = Settings(
        smtp_host="127.0.0.1",
        mail_from="no-reply@myntos.no",
        mail_guard_enabled=False,
    )
    cf_settings = Settings(
        cloudflare_account_id="acct-123",
        cloudflare_email_token=SecretStr("secret-token"),
        mail_from="no-reply@myntos.no",
        mail_guard_enabled=False,
    )
    bad_mail = mail.Mail(to=bad_addr, subject="Hei", text="Test")

    formatter = logging.Formatter("%(levelname)s %(message)s")
    with caplog.at_level(logging.ERROR, logger="myntos.core.mail"):
        smtp_res = await mail.SmtpMailer(smtp_settings).send(bad_mail)
        cf_res = await mail.CloudflareMailer(cf_settings).send(bad_mail)

    assert smtp_res.sent is False
    assert cf_res.sent is False
    for record in caplog.records:
        rendered = formatter.format(record)
        assert "hemmelignavn" not in rendered
        assert bad_addr not in rendered


# --- 3. Norwegian IDN domains across mail.py, doc_mail.py, reminders, and mail_guard.py ---


async def test_mail_norwegian_idn_uses_ascii_punycode_on_wire_and_detects_cloudflare_bounces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    try:
        puny_sender_domain = "xn--blbr-roah.no"
        puny_recip_domain = "xn--stre-fjord-zcb.no"
        puny_reply_domain = "ålesund-regnskap.no".encode("idna").decode("ascii")

        # resolve_sender matches Unicode from_address against Punycode MAIL_FROM.
        aligned_settings = Settings(
            mail_from=f"no-reply@{puny_sender_domain}",
            mail_from_name="Blåbær AS",
        )
        msg_aligned = mail.build_message(
            mail.Mail(
                to="ola@østre-fjord.no",
                from_address="kontakt@blåbær.no",
                reply_to="svar@ålesund-regnskap.no",
                subject="Invitasjon",
                text="Hei Ola",
            ),
            aligned_settings,
        )
        assert f"kontakt@{puny_sender_domain}" in str(msg_aligned["From"])
        assert str(msg_aligned["To"]) == f"ola@{puny_recip_domain}"
        assert str(msg_aligned["Reply-To"]) == f"svar@{puny_reply_domain}"
        assert f"@{puny_sender_domain}>" in str(msg_aligned["Message-ID"])

        # Raw MIME serialization must never emit RFC-illegal =?utf-8?q?...?= in domains,
        # and as_bytes() + SMTP non-SMTPUTF8 serialization must succeed cleanly.
        wire_text = msg_aligned.as_string()
        assert "=?utf-8?" not in str(msg_aligned["To"]).lower()
        assert f"To: ola@{puny_recip_domain}" in wire_text
        assert len(msg_aligned.as_bytes()) > 0
        assert len(msg_aligned.as_bytes(policy=SMTP_EMAIL_POLICY)) > 0

        # smtplib.SMTP.send_message without SMTPUTF8 must accept the wire message.
        captured_smtp: list[tuple[str, list[str]]] = []

        class _AsciiOnlySMTP(smtplib.SMTP):
            def __init__(self) -> None:
                self.esmtp_features = {}
                self.does_esmtp = True
                self.ehlo_resp = b"250 OK"
                self.helo_resp = None
                self.local_hostname = "localhost"

            def sendmail(
                self,
                from_addr: str,
                to_addrs: str | Sequence[str],
                msg: Any,
                mail_options: Sequence[str] = (),
                rcpt_options: Sequence[str] = (),
            ) -> dict[str, tuple[int, bytes]]:
                del msg, mail_options, rcpt_options
                recipients = [to_addrs] if isinstance(to_addrs, str) else list(to_addrs)
                captured_smtp.append((from_addr, recipients))
                return {}

        _AsciiOnlySMTP().send_message(msg_aligned)
        assert captured_smtp == [(f"kontakt@{puny_sender_domain}", [f"ola@{puny_recip_domain}"])]

        # CloudflareMailer sends Punycode envelopes and detects Punycode permanent bounces.
        captured_json: list[dict[str, Any]] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            captured_json.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": {
                        "permanent_bounces": [f"ola@{puny_recip_domain}"],
                        "queued": [],
                    },
                },
            )

        monkeypatch.setattr(
            mail,
            "_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
        )
        cf_settings = Settings(
            cloudflare_account_id="acct-123",
            cloudflare_email_token=SecretStr("secret-token"),
            mail_from="post@blåbær.no",
            mail_guard_enabled=True,
            mail_check_mx=False,
        )
        delivery = await mail.CloudflareMailer(cf_settings).send(
            mail.Mail(to="ola@østre-fjord.no", subject="Hei", text="Test")
        )
        assert delivery.sent is False
        assert "permanent bounce" in (delivery.error or "")
        assert captured_json[0]["from"] == f"post@{puny_sender_domain}"
        assert captured_json[0]["recipients"] == [f"ola@{puny_recip_domain}"]
        assert f"To: ola@{puny_recip_domain}" in captured_json[0]["mime_message"]
        # Recorded bounce must suppress the Unicode spelling immediately.
        assert mail_guard.is_recipient_suppressed("ola@østre-fjord.no") is True
        assert mail_guard.is_recipient_suppressed(f"ola@{puny_recip_domain}") is True
    finally:
        mail_guard.reset_mail_guard()


class _FakeAsyncSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None


async def test_doc_mail_and_reminders_encode_norwegian_idn_and_match_punycode_refusals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = cast(AsyncSession, _FakeAsyncSession())
    mail_guard.reset_mail_guard()
    try:
        puny_sender = "faktura@xn--blbr-roah.no"
        puny_recip = "ola@xn--stre-fjord-zcb.no"

        # Unicode recipient and Punycode BCC targeting the same mailbox deduplicate cleanly.
        mime = doc_mail.build_document_mime_message(
            sender_email="faktura@blåbær.no",
            sender_name="Blåbær AS",
            recipient_email="ola@østre-fjord.no",
            bcc_email=puny_recip,
            reply_to="svar@blåbær.no",
            subject="Faktura 1001",
            text_body="Vedlagt faktura.",
        )
        assert str(mime["To"]) == puny_recip
        assert mime["Bcc"] is None
        assert "@xn--blbr-roah.no>" in str(mime["Message-ID"])
        assert len(mime.as_bytes(policy=SMTP_EMAIL_POLICY)) > 0

        # HTTP relay receives ASCII Punycode JSON fields while DocumentEmailLog keeps Unicode.
        captured_http: list[dict[str, Any]] = []

        def _http_handler(request: httpx.Request) -> httpx.Response:
            captured_http.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(202, json={"ok": True})

        monkeypatch.setattr(
            doc_mail,
            "_http_client",
            lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(_http_handler)),
        )
        http_cfg = doc_mail.EeaDocMailSettings(
            eea_doc_mail_http_url="https://relay.example.eu/send",
            eea_doc_mail_http_api_key=SecretStr("relay-key"),
            eea_doc_mail_http_from="faktura@blåbær.no",
        )
        http_result = await doc_mail.send_document_email(
            db,
            company_id=1,
            document_kind=DocumentEmailKind.FAKTURA,
            document_ref_id=10,
            recipient_email="ola@østre-fjord.no",
            subject="Faktura 1001",
            text_body="Hei",
            settings=http_cfg,
        )
        assert http_result.sent is True
        assert http_result.log.recipient_email == "ola@østre-fjord.no"
        assert captured_http[0]["from"] == puny_sender
        assert captured_http[0]["to"] == [puny_recip]
        assert f"To: {puny_recip}" in captured_http[0]["mime_message"]

        # SMTP partial refusal keyed by Punycode matches Unicode recipient in doc_mail.
        smtp_cfg = doc_mail.EeaDocMailSettings(
            eea_doc_mail_smtp_host="127.0.0.1",
            eea_doc_mail_smtp_port=2525,
            eea_doc_mail_smtp_from="faktura@blåbær.no",
            eea_doc_mail_smtp_use_tls=False,
        )
        monkeypatch.setattr(
            doc_mail,
            "_deliver_smtp",
            lambda _msg, _cfg: {puny_recip: (550, b"5.1.1 user unknown")},
        )
        refused_doc = await doc_mail.send_document_email(
            db,
            company_id=1,
            document_kind=DocumentEmailKind.FAKTURA,
            document_ref_id=11,
            recipient_email="ola@østre-fjord.no",
            subject="Faktura 1002",
            text_body="Hei",
            settings=smtp_cfg,
        )
        assert refused_doc.sent is False
        assert refused_doc.log.status == DocumentEmailStatus.FEILET
        assert "SMTP 550" in (refused_doc.error or "")
        assert mail_guard.is_recipient_suppressed("ola@østre-fjord.no") is True

        # Same Punycode refusal match in doc_mail_reminders.
        mail_guard.reset_mail_guard()
        rem_res = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="ola@østre-fjord.no",
            subject="MVA-frist",
            text_body="Frist i morgen.",
            settings=smtp_cfg,
            app_settings=Settings(mail_guard_enabled=True, mail_check_mx=False),
        )
        assert rem_res.sent is False
        assert rem_res.transient is False
        assert "SMTP 550" in (rem_res.error or "")
        assert mail_guard.is_recipient_suppressed("ola@østre-fjord.no") is True
    finally:
        mail_guard.reset_mail_guard()


async def test_mail_guard_unifies_unicode_and_punycode_idn_keys_and_mx_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    try:
        unicode_addr = "ola@østre-fjord.no"
        puny_addr = "ola@xn--stre-fjord-zcb.no"
        cfg = Settings(
            mail_guard_enabled=True,
            mail_check_mx=False,
            mail_duplicate_cooldown_seconds=60,
            mail_max_per_recipient_per_hour=2,
        )

        # Duplicate cooldown cannot be bypassed by alternating Unicode and Punycode.
        first = await mail_guard.guard_outbound_mail(
            recipient=unicode_addr, subject="Bekreft e-post", settings=cfg
        )
        second = await mail_guard.guard_outbound_mail(
            recipient=puny_addr, subject="Bekreft e-post", settings=cfg
        )
        assert first.allowed is True
        assert second.allowed is False
        assert "duplicate" in (second.reason or "")

        # Per-recipient hourly cap shares one bucket across Unicode and Punycode.
        third = await mail_guard.guard_outbound_mail(
            recipient=puny_addr, subject="Annet emne", settings=cfg
        )
        fourth = await mail_guard.guard_outbound_mail(
            recipient=unicode_addr, subject="Tredje emne", settings=cfg
        )
        assert third.allowed is True
        assert fourth.allowed is False
        assert "per-recipient" in (fourth.reason or "")

        # MX cache shares one entry across Unicode and Punycode spellings.
        dns_calls = 0

        async def _fake_resolve(_domain: str) -> bool:
            nonlocal dns_calls
            dns_calls += 1
            return True

        monkeypatch.setattr(mail_guard, "_resolve_domain_deliverable", _fake_resolve)
        assert await mail_guard.check_domain_deliverable("østre-fjord.no") is True
        assert await mail_guard.check_domain_deliverable("xn--stre-fjord-zcb.no") is True
        assert await mail_guard.check_domain_deliverable("ØSTRE-FJORD.NO") is True
        assert dns_calls == 1
    finally:
        mail_guard.reset_mail_guard()
