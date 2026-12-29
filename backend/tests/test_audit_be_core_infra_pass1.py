"""Regression tests for be-core-infra pass 1 security and reliability audit."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.core import (
    brand,
    doc_mail,
    doc_mail_reminders,
    mail,
    mail_guard,
    media_subprocess,
    reencrypt_data,
    security,
    turnstile,
    urls,
    xml_safe,
)
from myntos.core.amount_parse import parse_optional_int, parse_strict_decimal
from myntos.core.config import Settings, get_settings
from myntos.core.formatting import format_kroner
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.faktura.portal_models import DocumentEmailKind, DocumentEmailStatus
from myntos.domain.identity.errors import TurnstileVerificationError

pytestmark = pytest.mark.usefixtures("test_settings")


# --- 1. brand.py: RFC 2606 test sentinel in production mode -------------------


def test_brand_treats_test_fixture_app_example_as_hosted_even_in_production() -> None:
    prod_fixture = Settings(
        environment="production",
        database_url="postgresql+asyncpg://prod:secret@db.internal/myntos",
        frontend_base_url="https://app.example",
        cors_origins=["https://app.example"],
    )
    assert brand.is_self_hosted_deployment(prod_fixture) is False
    assert brand.public_api_url(prod_fixture) == brand.active_brand().public_api_url
    assert brand.public_website_url(prod_fixture) == brand.active_brand().website_url

    upper_fixture = Settings(
        environment="production",
        database_url="postgresql+asyncpg://prod:secret@db.internal/myntos",
        frontend_base_url="HTTPS://APP.EXAMPLE/",
        cors_origins=["https://app.example"],
    )
    assert brand.is_self_hosted_deployment(upper_fixture) is False

    # Explicit PUBLIC_API_BASE_URL still marks self-hosted.
    split_override = Settings(
        environment="production",
        database_url="postgresql+asyncpg://prod:secret@db.internal/myntos",
        frontend_base_url="https://app.example",
        public_api_base_url="https://api.custom.no",
        cors_origins=["https://app.example"],
    )
    assert brand.is_self_hosted_deployment(split_override) is True
    assert brand.public_api_url(split_override) == "https://api.custom.no"


# --- 2. mail.py: Reply-To validation, MIME token safety, Cloudflare ID --------


@pytest.mark.parametrize(
    "bad_reply_to",
    [
        "kontakt@myntos.no, evil@attacker.no",
        "Admin <kontakt@myntos.no>",
        "not-an-address",
        "a@b.no\r\nBcc: evil@attacker.no",
    ],
)
def test_mail_build_message_rejects_malformed_or_multi_reply_to(bad_reply_to: str) -> None:
    cfg = Settings(mail_from="no-reply@myntos.no")
    with pytest.raises(ValueError, match="reply-to"):
        mail.build_message(
            mail.Mail(to="kari@fjord.no", subject="Hei", text="Test", reply_to=bad_reply_to),
            cfg,
        )


def test_mail_build_message_sanitizes_mime_types_and_inline_cids() -> None:
    cfg = Settings(mail_from="no-reply@myntos.no")
    msg = mail.build_message(
        mail.Mail(
            to="kari@fjord.no",
            subject="Hei",
            text="Test",
            html="<p>Hei</p>",
            images=(
                mail.InlineImage(
                    cid="logo\r\nInjected: 1",
                    data=b"\x89PNG",
                    subtype="png; name=evil.html\r\nX-Bad: 1",
                ),
            ),
            attachments=(
                mail.MailAttachment(
                    filename="faktura.pdf",
                    data=b"%PDF-1.4",
                    maintype="application\r\nX-Bad: 1",
                    subtype="pdf; charset=utf-8",
                ),
            ),
        ),
        cfg,
    )
    serialized = msg.as_string()
    assert "\nX-Bad:" not in serialized
    assert "\nInjected:" not in serialized
    assert all(p.get("X-Bad") is None and p.get("Injected") is None for p in msg.walk())
    pdf_parts = [p for p in msg.walk() if p.get_filename() == "faktura.pdf"]
    assert len(pdf_parts) == 1
    assert pdf_parts[0].get_content_type() == "application/octet-stream"


async def test_cloudflare_mailer_strips_account_id_and_rejects_path_traversal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_urls: list[str] = []
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_auth.append(request.headers["Authorization"])
        return httpx.Response(
            200,
            json={"success": True, "errors": [], "result": {"queued": ["kari@fjord.no"]}},
        )

    monkeypatch.setattr(
        mail, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    valid_cfg = Settings(
        mail_from="no-reply@myntos.no",
        cloudflare_account_id="  acc-123  ",
        cloudflare_email_token="  tok-secret  ",
        mail_check_mx=False,
    )
    res = await mail.CloudflareMailer(valid_cfg).send(
        mail.Mail(to="kari@fjord.no", subject="Hei", text="Test")
    )
    assert res.sent is True
    assert seen_urls == [
        "https://api.cloudflare.com/client/v4/accounts/acc-123/email/sending/send_raw"
    ]
    assert seen_auth == ["Bearer tok-secret"]

    bad_cfg = Settings(
        mail_from="no-reply@myntos.no",
        cloudflare_account_id="../evil/path",
        cloudflare_email_token="tok-secret",
        mail_check_mx=False,
    )
    bad_res = await mail.CloudflareMailer(bad_cfg).send(
        mail.Mail(to="ola@fjord.no", subject="Hei", text="Test")
    )
    assert bad_res.sent is False
    assert bad_res.error == "invalid Cloudflare account ID"
    assert len(seen_urls) == 1


# --- 3. doc_mail.py & doc_mail_reminders.py -----------------------------------


def test_doc_mail_mime_sanitizes_content_types_and_enforces_attachment_cap() -> None:
    msg = doc_mail.build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Fjord AS",
        recipient_email="kunde@sorvindu.no",
        subject="Faktura 1",
        text_body="Hei",
        html_body="<p>Hei</p>",
        inline_images=[
            doc_mail.InlineImage(
                content_id="logo",
                filename="logo.jpg",
                data=b"\xff\xd8\xff",
                content_type="text/html; charset=utf-8",
            )
        ],
        attachments=[
            doc_mail.DocumentAttachment(
                filename="vedlegg.pdf",
                data=b"%PDF-1.4",
                content_type="application/pdf; name=evil.html\r\nX-Injected: 1",
            )
        ],
    )
    assert "\nX-Injected:" not in msg.as_string()
    assert all(p.get("X-Injected") is None for p in msg.walk())
    # Non-image inline content_type falls back to image/jpeg; pdf strips parameters.
    related = [p for p in msg.walk() if p.get("Content-ID") == "<logo>"]
    assert len(related) == 1
    assert related[0].get_content_type() == "image/jpeg"
    attached = [p for p in msg.walk() if p.get_filename() == "vedlegg.pdf"]
    assert len(attached) == 1
    assert attached[0].get_content_type() == "application/pdf"

    # Combined attachments exceeding MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES are refused.
    half = (doc_mail.MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES // 2) + 1
    with pytest.raises(InvalidPortalRequestError, match="20 MB"):
        doc_mail.build_document_mime_message(
            sender_email="faktura@post.myntos.no",
            sender_name="Fjord AS",
            recipient_email="kunde@sorvindu.no",
            subject="Faktura 2",
            text_body="Hei",
            attachments=[
                doc_mail.DocumentAttachment(filename="a.pdf", data=b"x" * half),
                doc_mail.DocumentAttachment(filename="b.pdf", data=b"y" * half),
            ],
        )


async def test_doc_mail_refuses_cleartext_non_loopback_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://prod:secret@db.internal/myntos")
    get_settings.cache_clear()
    try:
        msg = doc_mail.build_document_mime_message(
            sender_email="faktura@post.myntos.no",
            sender_name="Fjord AS",
            recipient_email="kunde@sorvindu.no",
            subject="Faktura 1",
            text_body="Hei",
        )
        insecure_smtp = doc_mail.EeaDocMailSettings(
            eea_doc_mail_smtp_host="smtp.external.eu",
            eea_doc_mail_smtp_port=587,
            eea_doc_mail_smtp_from="faktura@post.myntos.no",
            eea_doc_mail_smtp_use_tls=False,
        )
        with pytest.raises(RuntimeError, match="EEA_DOC_MAIL_SMTP_USE_TLS=false"):
            doc_mail._deliver_smtp(msg, insecure_smtp)

        insecure_http = doc_mail.EeaDocMailSettings(
            eea_doc_mail_http_url="http://relay.external.eu/send",
            eea_doc_mail_http_api_key="secret",
            eea_doc_mail_http_from="faktura@post.myntos.no",
        )
        with pytest.raises(RuntimeError, match="plain HTTP"):
            await doc_mail._deliver_http(
                message=msg,
                sender_email="faktura@post.myntos.no",
                recipient_email="kunde@sorvindu.no",
                subject="Faktura 1",
                text_body="Hei",
                html_body=None,
                attachments=(),
                settings=insecure_http,
            )

        bad_scheme_http = doc_mail.EeaDocMailSettings(
            eea_doc_mail_http_url="ftp://relay.external.eu/send",
            eea_doc_mail_http_api_key="secret",
            eea_doc_mail_http_from="faktura@post.myntos.no",
        )
        with pytest.raises(RuntimeError, match="invalid EEA HTTP relay URL"):
            await doc_mail._deliver_http(
                message=msg,
                sender_email="faktura@post.myntos.no",
                recipient_email="kunde@sorvindu.no",
                subject="Faktura 1",
                text_body="Hei",
                html_body=None,
                attachments=(),
                settings=bad_scheme_http,
            )
    finally:
        get_settings.cache_clear()


async def test_doc_mail_blocks_placeholder_domain_at_warning_not_error(
    database_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.eu",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
    )
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            with caplog.at_level(logging.WARNING, logger="myntos.core.doc_mail"):
                result = await doc_mail.send_document_email(
                    db,
                    company_id=1,
                    document_kind=DocumentEmailKind.FAKTURA,
                    document_ref_id=99,
                    recipient_email="kunde@example.com",
                    subject="Faktura 99",
                    text_body="Hei",
                    settings=cfg,
                )
        assert result.sent is False
        assert result.log.status is DocumentEmailStatus.FEILET
        assert result.error is not None and "reserved" in result.error
        error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert error_records == []
    finally:
        await engine.dispose()


async def test_doc_mail_reminders_blocks_list_unsubscribe_header_breakout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[Any] = []

    def _capture(message: Any, _settings: Any) -> None:
        captured.append(message)
        return None

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _capture)
    mail_guard.reset_mail_guard()
    smtp_cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.eu",
        eea_doc_mail_smtp_from="varsel@post.myntos.no",
    )
    app_cfg = Settings(mail_check_mx=False)

    res_bad = await doc_mail_reminders.send_eea_reminder_email(
        recipient_email="kari@fjord.no",
        subject="Frist",
        text_body="Hei",
        list_unsubscribe_url="https://api.myntos.no/u>, <mailto:evil@attacker.no",
        settings=smtp_cfg,
        app_settings=app_cfg,
    )
    assert res_bad.sent is True
    assert captured[-1]["List-Unsubscribe"] is None
    assert captured[-1]["List-Unsubscribe-Post"] is None

    res_ok = await doc_mail_reminders.send_eea_reminder_email(
        recipient_email="ola@fjord.no",
        subject="Frist 2",
        text_body="Hei",
        list_unsubscribe_url="https://api.myntos.no/api/v1/account/notifications/deadline-email/unsubscribe?token=abc",
        settings=smtp_cfg,
        app_settings=app_cfg,
    )
    assert res_ok.sent is True
    assert captured[-1]["List-Unsubscribe"] == (
        "<https://api.myntos.no/api/v1/account/notifications/deadline-email/unsubscribe?token=abc>"
    )
    assert captured[-1]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


# --- 4. media_subprocess.py: sibling task cleanup & ProcessLookupError race ---


async def test_communicate_bounded_cancels_siblings_on_overflow_and_handles_kill_race() -> None:
    # Child emits more than max_stdout_bytes immediately.
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        "import sys; sys.stdout.buffer.write(b'A' * 200000); sys.stdout.buffer.flush()",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=media_subprocess.safe_media_subprocess_env(),
    )
    with pytest.raises(media_subprocess.SubprocessOutputLimitError):
        await media_subprocess.communicate_bounded(
            proc,
            b"x" * 1024,
            timeout_seconds=5.0,
            max_stdout_bytes=1024,
        )
    assert proc.returncode is not None

    # Simulate ProcessLookupError racing inside proc.kill() during timeout cleanup.
    class _RacingProc:
        stdin = None
        stdout = None
        stderr = None
        returncode: int | None = None

        def kill(self) -> None:
            self.returncode = 0
            raise ProcessLookupError("already exited")

        async def wait(self) -> int:
            await asyncio.sleep(0.05)
            return 0

    racing = _RacingProc()
    with pytest.raises(TimeoutError):
        await media_subprocess.communicate_bounded(
            racing,  # type: ignore[arg-type]
            b"",
            timeout_seconds=0.005,
            max_stdout_bytes=1024,
        )


# --- 5. security.py: production origin checks & multi-slash path limit --------


@pytest.mark.parametrize(
    "origin",
    [
        "https://127.0.0.2",
        "https://[::ffff:127.0.0.1]",
        "https://[::]",
        "https://user:pass@myntos.no",
        "https://myntos.no/extra/path",
        "https://myntos.no?q=1",
        "https://[bad-ipv6",
        "https://myntos.no:99999",
    ],
)
def test_is_insecure_production_origin_rejects_loopback_ranges_userinfo_and_malformed(
    origin: str,
) -> None:
    assert security.is_insecure_production_origin(origin) is True


def test_is_insecure_production_origin_accepts_valid_https_origins() -> None:
    assert security.is_insecure_production_origin("https://myntos.no") is False
    assert security.is_insecure_production_origin("https://regnskap.example.no:8443") is False


def test_body_size_limit_normalizes_redundant_slashes_for_small_bodies() -> None:
    async def _noop(scope: Any, receive: Any, send: Any) -> None:
        del scope, receive, send

    mw = security.BodySizeLimitMiddleware(
        _noop,
        body=2 * 1024 * 1024,
        upload=64 * 1024 * 1024,
        large_uploads=(),
        small_bodies=((re.compile(r"^/api/v1/webhooks/ademico$"), 256 * 1024),),
    )
    limit, named = mw._limit({"path": "//api/v1/webhooks/ademico", "headers": []})
    assert limit == 256 * 1024
    assert named == 256 * 1024


# --- 6. urls.py: backslash, invalid port, whitespace, C1/Unicode separators ---


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://evil.example\\@trusted.no/",
        "https://trusted.no\\path",
        "https://trusted.no:abc/path",
        "https://trusted.no:99999/path",
        "https://trusted.no/has space",
        "https://trusted.no/line\u2028sep",
        "https://trusted.no/c1\x85char",
    ],
)
def test_safe_https_url_rejects_url_confusion_and_invalid_ports(bad_url: str) -> None:
    assert urls.safe_https_url(bad_url) is None


# --- 7. turnstile.py: stripped secret & fail-closed on non-JSON 4xx -----------


async def test_turnstile_strips_secret_and_fails_closed_on_non_json_4xx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_secrets: list[str] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen_secrets.append(request.content.decode("utf-8"))
        return httpx.Response(200, json={"success": True})

    monkeypatch.setattr(
        turnstile, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))
    )
    cfg = Settings(turnstile_site_key="site-k", turnstile_secret_key="  sec-k  ")
    await turnstile.verify_turnstile("tok-1", remote_ip=" 1.2.3.4 ", settings=cfg)
    assert "secret=sec-k" in seen_secrets[0]
    assert "remoteip=1.2.3.4" in seen_secrets[0]

    def html_403(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="<html>Forbidden</html>")

    monkeypatch.setattr(
        turnstile, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(html_403))
    )
    with pytest.raises(TurnstileVerificationError):
        await turnstile.verify_turnstile("tok-1", settings=cfg)


# --- 8. xml_safe.py: default_namespace overridden by explicit prefix ----------


def test_serialize_xml_no_spurious_xmlns_reset_when_default_ns_is_prefixed() -> None:
    ns = "urn:example:ns"
    root = ET.Element(f"{{{ns}}}Root")
    child = ET.SubElement(root, "PlainChild")
    child.text = "ok"
    rendered = xml_safe.serialize_xml_str(
        root,
        default_namespace=ns,
        namespaces={"p": ns},
        xml_declaration=False,
    )
    assert 'xmlns:p="urn:example:ns"' in rendered
    assert 'xmlns=""' not in rendered
    reparsed = xml_safe.parse_xml_clark(rendered.encode("utf-8"))
    assert reparsed.tag == f"{{{ns}}}Root"
    assert reparsed[0].tag == "PlainChild"


# --- 9. formatting.py & amount_parse.py ---------------------------------------


def test_format_kroner_handles_dot_thousands_and_comma_decimal() -> None:
    assert format_kroner(Decimal("12345.60"), thousands_sep=".", decimal_sep=",") == "12.345,60"
    assert format_kroner(Decimal("12345.60"), thousands_sep=",", decimal_sep=".") == "12,345.60"
    assert format_kroner(Decimal("-12345.60"), thousands_sep=" ", decimal_sep=",") == "-12 345,60"


def test_amount_parse_rejects_extreme_exponent_zero_decimals() -> None:
    assert parse_strict_decimal(Decimal("0.00")) == Decimal("0.00")
    assert parse_optional_int(Decimal("-0.00")) == 0
    with pytest.raises(ValueError, match="tallområde"):
        parse_strict_decimal(Decimal("0E+999999999"))
    with pytest.raises(ValueError, match="tallområde"):
        parse_optional_int(Decimal("0E+999999999"))


# --- 10. config.py & reencrypt_data.py ----------------------------------------


def test_config_nav_production_host_check_and_blank_field_normalization() -> None:
    local_mock = Settings(
        maskinporten_well_known_url="http://localhost:9999/.well-known/oauth-authorization-server",
        cloudflare_account_id="   ",
        feedback_notify_to="  ",
    )
    assert (
        local_mock.resolved_nav_sykepenger_base_url == "https://sykepenger-api.ekstern.dev.nav.no"
    )
    assert local_mock.cloudflare_account_id is None
    assert local_mock.feedback_notify_to is None

    prod_mp = Settings(
        maskinporten_well_known_url="https://maskinporten.no/.well-known/oauth-authorization-server"
    )
    assert prod_mp.resolved_nav_sykepenger_base_url == "https://sykepenger-api.nav.no"


async def test_reencrypt_fields_ignores_whitespace_only_webhook_key(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", "   ")
    get_settings.cache_clear()
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            summary = await reencrypt_data.reencrypt_fields(
                db,
                cipher=None,
                apply=False,
                include_payroll_pii=False,
                include_webhooks=True,
            )
            assert summary.webhooks_scanned == 0
    finally:
        await engine.dispose()
        get_settings.cache_clear()
