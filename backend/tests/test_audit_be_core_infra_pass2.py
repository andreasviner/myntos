"""Regression tests for be-core-infra pass 2 security and reliability audit."""

from __future__ import annotations

import json
import logging
import smtplib
import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import dns.exception
import dns.name
import dns.resolver
import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.core import (
    amount_parse,
    doc_mail,
    doc_mail_reminders,
    field_crypto,
    mail,
    mail_guard,
    security,
    xml_safe,
)
from myntos.core.config import Settings, get_settings
from myntos.domain.faktura.portal_models import DocumentEmailKind, DocumentEmailStatus

pytestmark = pytest.mark.usefixtures("test_settings")


# --- 1. doc_mail.py: 3xx redirect fail-closed, HTTP JSON MIME sanitization,
#        and mail_guard_enabled toggle on bounce suppression -------------------


async def test_doc_mail_http_sanitizes_json_fields_and_rejects_3xx_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []
    status_to_return = {"code": 202}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(status_to_return["code"], json={"ok": True})

    monkeypatch.setattr(
        doc_mail,
        "_http_client",
        lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )
    cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_http_url="https://relay.eea.eu/send",
        eea_doc_mail_http_api_key="relay-secret",
        eea_doc_mail_http_from="faktura@post.myntos.no",
    )
    msg = doc_mail.build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Fjord AS",
        recipient_email="kunde@sorvindu.no",
        subject="Faktura 1",
        text_body="Hei",
        html_body="<p>Hei</p>",
    )

    await doc_mail._deliver_http(
        message=msg,
        sender_email="faktura@post.myntos.no",
        recipient_email="kunde@sorvindu.no",
        subject="Faktura 1\r\nBcc: evil@attacker.no",
        text_body="Hei",
        html_body="<p>Hei</p>",
        attachments=[
            doc_mail.DocumentAttachment(
                filename="vedlegg.pdf",
                data=b"%PDF-1.4",
                content_type="application/pdf; name=evil.html\r\nX-Injected: 1",
            ),
            doc_mail.DocumentAttachment(
                filename="bad.bin",
                data=b"abc",
                content_type="application\r\nX-Bad: 1/octet-stream",
            ),
        ],
        inline_images=[
            doc_mail.InlineImage(
                content_id="<>",
                filename="skip.png",
                data=b"PNG",
                content_type="image/png",
            ),
            doc_mail.InlineImage(
                content_id="<logo>",
                filename="logo.jpg",
                data=b"JPG",
                content_type="text/html; charset=utf-8",
            ),
        ],
        settings=cfg,
    )

    assert len(captured) == 1
    body = captured[0]
    assert "\r" not in body["subject"] and "\n" not in body["subject"]
    assert body["attachments"][0]["content_type"] == "application/pdf"
    assert body["attachments"][1]["content_type"] == "application/octet-stream"
    assert len(body["inline_images"]) == 1
    assert body["inline_images"][0]["content_id"] == "logo"
    assert body["inline_images"][0]["content_type"] == "image/jpeg"

    # A 3xx redirect (with follow_redirects=False) must NEVER count as sent.
    status_to_return["code"] = 302
    with pytest.raises(doc_mail._HttpRelayStatusError) as exc_info:
        await doc_mail._deliver_http(
            message=msg,
            sender_email="faktura@post.myntos.no",
            recipient_email="kunde@sorvindu.no",
            subject="Faktura 1",
            text_body="Hei",
            html_body=None,
            attachments=(),
            settings=cfg,
        )
    assert exc_info.value.status_code == 302


async def test_doc_mail_honors_mail_guard_enabled_false_for_bounce_suppression(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    mail_guard.record_recipient_bounce("suppressed@sorvindu.no")
    assert mail_guard.is_recipient_suppressed("suppressed@sorvindu.no")

    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _msg, _cfg: None)
    smtp_cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.eu",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
    )
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # Guard enabled (default): suppressed recipient is blocked.
        async with sessions() as db:
            blocked = await doc_mail.send_document_email(
                db,
                company_id=1,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=1,
                recipient_email="suppressed@sorvindu.no",
                subject="Faktura 1",
                text_body="Hei",
                settings=smtp_cfg,
            )
            assert blocked.sent is False
            assert blocked.log.status is DocumentEmailStatus.FEILET

        # Guard explicitly disabled: operator override lets the invoice through.
        monkeypatch.setenv("MAIL_GUARD_ENABLED", "false")
        get_settings.cache_clear()
        async with sessions() as db:
            allowed = await doc_mail.send_document_email(
                db,
                company_id=1,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=2,
                recipient_email="suppressed@sorvindu.no",
                subject="Faktura 2",
                text_body="Hei",
                settings=smtp_cfg,
            )
            assert allowed.sent is True
            assert allowed.log.status is DocumentEmailStatus.SENDT
    finally:
        await engine.dispose()
        get_settings.cache_clear()
        mail_guard.reset_mail_guard()


# --- 2. doc_mail_reminders.py: non-deliverable domain logged at WARNING -------


async def test_doc_mail_reminders_logs_non_deliverable_domain_at_warning_not_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    smtp_cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.eu",
        eea_doc_mail_smtp_from="varsel@post.myntos.no",
    )
    app_cfg = Settings(mail_guard_enabled=False, mail_check_mx=False)
    with caplog.at_level(logging.WARNING, logger="myntos.core.doc_mail_reminders"):
        res = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="kunde@example.com",
            subject="Frist",
            text_body="Hei",
            settings=smtp_cfg,
            app_settings=app_cfg,
        )
    assert res.sent is False
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    assert any(r.levelno == logging.WARNING for r in caplog.records)


# --- 3. mail.py: SMTPResponseException zero-PII, 3xx CF, address validation ---


async def test_smtp_mailer_omits_exc_info_for_smtp_response_exceptions(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_recipient = "hemmelig.bruker@sorvindu.no"

    def _boom(_self: mail.SmtpMailer, _msg: Any) -> None:
        raise smtplib.SMTPDataError(554, f"5.7.1 Rejected for <{secret_recipient}>".encode())

    monkeypatch.setattr(mail.SmtpMailer, "_deliver", _boom)
    mailer = mail.SmtpMailer(
        Settings(
            mail_from="no-reply@myntos.no",
            smtp_host="smtp.fjord.no",
            mail_guard_enabled=False,
        )
    )
    with caplog.at_level(logging.ERROR, logger="myntos.core.mail"):
        delivery = await mailer.send(mail.Mail(to=secret_recipient, subject="Hei", text="Test"))

    assert delivery.sent is False
    assert delivery.error == "SMTPDataError"
    error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(error_records) == 1
    assert error_records[0].exc_info is None
    assert secret_recipient not in error_records[0].getMessage()
    assert "code=554" in error_records[0].getMessage()


def test_cloudflare_problem_rejects_3xx_redirect_cleanly() -> None:
    resp = httpx.Response(302, headers={"Location": "https://other.example"})
    problem, recipient_issue = mail._cloudflare_problem(resp, recipient="kari@fjord.no")
    assert problem == "HTTP 302"
    assert recipient_issue is False


@pytest.mark.parametrize(
    "bad_addr",
    [
        "user@foo/bar.no",
        "user@exam\u200bple.no",
        "user@-example.no",
        "user@example-.no",
        "user@" + ("a" * 64) + ".no",
        ("a" * 65) + "@fjord.no",
    ],
)
def test_mail_validate_address_rejects_invalid_dns_labels_and_invisible_format_chars(
    bad_addr: str,
) -> None:
    with pytest.raises(ValueError, match="invalid recipient email address"):
        mail._validate_address(bad_addr)


def test_mail_validate_address_accepts_norwegian_idn_domain() -> None:
    assert mail._validate_address("ola@østre-fjord.no") == "ola@østre-fjord.no"


# --- 4. mail_guard.py: no timeout cache poisoning, syntax error fail-closed ---


async def test_mail_guard_does_not_cache_transient_timeout_and_rejects_syntax_and_all_null_mx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeRecord:
        def __init__(self, preference: int, exchange: str) -> None:
            self.preference = preference
            self.exchange = exchange

    calls = {"count": 0}

    class _SequenceResolver:
        def __init__(self) -> None:
            self.lifetime = 2.0
            self.timeout = 2.0

        async def resolve(self, _domain: str, _rdtype: str) -> list[Any]:
            calls["count"] += 1
            if calls["count"] == 1:
                raise dns.resolver.LifetimeTimeout
            raise dns.resolver.NXDOMAIN

    mail_guard.reset_mail_guard()
    monkeypatch.setattr(dns.asyncresolver, "Resolver", _SequenceResolver)
    # First lookup hits timeout -> fails open, MUST NOT poison cache.
    assert await mail_guard.check_domain_deliverable("flaky-nx.no") is True
    # Second lookup re-queries DNS and observes NXDOMAIN -> False (and caches it).
    assert await mail_guard.check_domain_deliverable("flaky-nx.no") is False
    assert calls["count"] == 2
    assert await mail_guard.check_domain_deliverable("flaky-nx.no") is False
    assert calls["count"] == 2

    # DNS syntax error (LabelTooLong) must return False, never fail open.
    class _SyntaxErrorResolver:
        def __init__(self) -> None:
            self.lifetime = 2.0
            self.timeout = 2.0

        async def resolve(self, _domain: str, _rdtype: str) -> list[Any]:
            raise dns.name.LabelTooLong

    mail_guard.reset_mail_guard()
    monkeypatch.setattr(dns.asyncresolver, "Resolver", _SyntaxErrorResolver)
    assert await mail_guard.check_domain_deliverable("bad-label.no") is False

    # Multiple Null MX records (all pointing to ".") must return False.
    class _MultiNullMxResolver:
        def __init__(self) -> None:
            self.lifetime = 2.0
            self.timeout = 2.0

        async def resolve(self, _domain: str, rdtype: str) -> list[Any]:
            if rdtype == "MX":
                return [_FakeRecord(0, "."), _FakeRecord(10, ".")]
            raise dns.resolver.NoAnswer

    mail_guard.reset_mail_guard()
    monkeypatch.setattr(dns.asyncresolver, "Resolver", _MultiNullMxResolver)
    assert await mail_guard.check_domain_deliverable("multi-null-mx.no") is False


# --- 5. amount_parse.py: unbounded precision DoS & non-ASCII digits -----------


@pytest.mark.parametrize(
    "bad_input",
    [
        "1." + ("0" * 50_000),
        "1." + ("0" * 50_000) + "1",
        Decimal("1." + ("0" * 200)),
        10**200,
        "\u0661\u0662\u0663",
        "\uff11\uff12\uff13,\uff15\uff10",
    ],
)
def test_amount_parse_rejects_unbounded_precision_and_non_ascii_digits(
    bad_input: object,
) -> None:
    with pytest.raises(ValueError):
        amount_parse.parse_strict_decimal(bad_input)


def test_amount_parse_keeps_normal_28_digit_decimal_divisions() -> None:
    third = Decimal(1) / Decimal(3)
    assert amount_parse.parse_strict_decimal(third) == third


# --- 6. field_crypto.py: malformed secondary fallback does not break primary --


def test_field_crypto_ignores_malformed_secondary_fallback_when_primary_is_valid(
    caplog: pytest.LogCaptureFixture,
) -> None:
    good_key = Fernet.generate_key().decode("ascii")
    cfg = Settings(
        data_encryption_key=good_key,
        government_token_key="not-a-valid-fernet-key",
    )
    with caplog.at_level(logging.WARNING, logger="myntos.core.field_crypto"):
        cipher = field_crypto.resolve_field_cipher(cfg)
    assert cipher is not None
    ct = cipher.encrypt("12345678903", aad="employee.bank_account")
    assert cipher.decrypt(ct, aad="employee.bank_account") == "12345678903"
    assert any("GOVERNMENT_TOKEN_KEY" in r.getMessage() for r in caplog.records)
    assert all("not-a-valid-fernet-key" not in r.getMessage() for r in caplog.records)

    # When the malformed fallback IS the only key (primary), it must still fail closed.
    only_bad = Settings(government_token_key="not-a-valid-fernet-key")
    with pytest.raises(field_crypto.FieldEncryptionError):
        field_crypto.resolve_field_cipher(only_bad)


# --- 7. security.py: log redaction double-slash/secrets & read_bounded_body ---


def test_redact_access_log_scrubs_double_slash_tokens_and_secret_query_params() -> None:
    assert (
        security.redact_access_log_value("GET /api/v1/vis-dokument//secret-tok-123 HTTP/1.1")
        == "GET /api/v1/vis-dokument//[REDACTED] HTTP/1.1"
    )
    assert (
        security.redact_access_log_value("GET /api/v1/frister/kalender//cal-secret.ics HTTP/1.1")
        == "GET /api/v1/frister/kalender//[REDACTED].ics HTTP/1.1"
    )
    redacted_qs = security.redact_access_log_value(
        "POST /api/v1/oauth/token?client_secret=cs123&code_verifier=cv456&api_key=ak789&secret=s0"
    )
    assert "cs123" not in redacted_qs
    assert "cv456" not in redacted_qs
    assert "ak789" not in redacted_qs
    assert "s0" not in redacted_qs


async def test_read_bounded_body_rejects_conflicting_and_non_ascii_content_length() -> None:
    async def _recv() -> dict[str, Any]:
        return {"type": "http.request", "body": b"hi", "more_body": False}

    # Conflicting duplicate Content-Length headers -> rejected (None).
    req_dup = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/x",
            "headers": [(b"content-length", b"2"), (b"content-length", b"10")],
        },
        receive=_recv,
    )
    assert await security.read_bounded_body(req_dup, max_bytes=100) is None

    # Underscore / sign in Content-Length -> rejected (None).
    req_weird = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/x",
            "headers": [(b"content-length", b"+2")],
        },
        receive=_recv,
    )
    assert await security.read_bounded_body(req_weird, max_bytes=100) is None

    # Matching duplicate valid Content-Length -> accepted.
    req_ok = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/x",
            "headers": [(b"content-length", b"2"), (b"content-length", b"2")],
        },
        receive=_recv,
    )
    assert await security.read_bounded_body(req_ok, max_bytes=100) == b"hi"


# --- 8. xml_safe.py: QName in default_namespace on unqualified root -----------


def test_serialize_xml_qname_value_does_not_hijack_unqualified_root_namespace() -> None:
    ns = "urn:example:types"
    xsi = "http://www.w3.org/2001/XMLSchema-instance"
    qname_val: Any = ET.QName(f"{{{ns}}}MyType")
    root = ET.Element("Root", {f"{{{xsi}}}type": qname_val})
    rendered = xml_safe.serialize_xml_str(root, default_namespace=ns, xml_declaration=False)
    reparsed = xml_safe.parse_xml_clark(rendered.encode("utf-8"))
    assert reparsed.tag == "Root"
    assert f'xmlns="{ns}"' not in rendered
    assert "ns0:MyType" in rendered
    assert f'xmlns:ns0="{ns}"' in rendered
