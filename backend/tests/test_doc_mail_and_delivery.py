"""Tests for EEA document mail transport, HTML rendering, logging, and ErrorRecorder zero-PII.

Covers:
- :mod:`myntos.core.doc_mail` settings resolution, startup diagnostics, MIME composition
  (``multipart/mixed`` + ``multipart/alternative`` + ``multipart/related`` CID logo + PDF),
  Norwegian characters, header-injection defenses, and BCC / Reply-To handling.
- Real ``_deliver_smtp`` protocol paths (port 587 STARTTLS, port 465/2465 SMTP_SSL,
  pre-DATA transient retry vs no-retry on DATA/auth, half-configured auth warning,
  display-name non-deliverable blocking, partial recipient refusal).
- Zero-PII failure classification across SMTP/TLS/timeout/HTTP errors + ``ErrorRecorder``
  fingerprinting so sensitive recipient addresses or passwords never enter logs or ``/drift/``.
- Exhaustive 100-combination ``HTMLParser`` audit of :func:`compose_email_bodies` across all
  5 invoice styles x 5 logo layouts x 2 languages x Reply-To states, plus XSS escaping.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import smtplib
import ssl
from datetime import date, timedelta
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import doc_mail
from myntos.core.config import Settings
from myntos.core.doc_mail import (
    DocumentAttachment,
    DocumentMailNotConfiguredError,
    EeaDocMailSettings,
    InlineImage,
    build_document_mime_message,
    eea_doc_mail_provider,
    get_eea_doc_mail_settings,
    is_eea_doc_mail_configured,
    log_eea_doc_mail_startup_status,
    send_document_email,
)
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import _current_lang
from myntos.domain.faktura.compliance.payment import _check_payment_reference
from myntos.domain.faktura.logo import EmailLogoLayout
from myntos.domain.faktura.models import PdfStyle, SalesDocument
from myntos.domain.faktura.pdf.render import build_sample_document
from myntos.domain.faktura.portal_email import (
    EMAIL_LOGO_CONTENT_ID,
    compose_email_bodies,
    email_logo_content_id,
)
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.faktura.portal_models import DocumentEmailStatus
from myntos.domain.ledger.models import Company
from myntos.domain.server_errors.recorder import boil_down
from tests.conftest import agent_tokens, register, verify_latest_email, write
from tests.test_cashflow_api import create_company


def _sessions_of(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(Any, client.app)
    provider = app.dependency_overrides.get(get_import_sessions, get_import_sessions)
    return cast(async_sessionmaker[AsyncSession], provider())


def _make_png(width: int = 160, height: int = 48) -> bytes:
    img = Image.new("RGBA", (width, height), (11, 122, 97, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _HtmlAttrAuditor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))


class _FakeSmtpClient:
    """In-memory SMTP double recording protocol calls in exact sequence."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        timeout: float = 15.0,
        context: ssl.SSLContext | None = None,
        ssl_mode: bool = False,
        refused_map: dict[str, tuple[int, bytes]] | None = None,
        fail_at: str | None = None,
        fail_exc: Exception | None = None,
        events: list[tuple[str, Any]] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.ssl_mode = ssl_mode
        self.refused_map = refused_map or {}
        self.fail_at = fail_at
        self.fail_exc = fail_exc
        self.events = events if events is not None else []
        self.events.append(("connect", (host, port, ssl_mode)))
        if self.fail_at == "connect" and self.fail_exc is not None:
            raise self.fail_exc

    def __enter__(self) -> _FakeSmtpClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.events.append(("close", None))

    def ehlo(self) -> tuple[int, bytes]:
        self.events.append(("ehlo", None))
        if self.fail_at == "ehlo" and self.fail_exc is not None:
            raise self.fail_exc
        return (250, b"OK")

    def starttls(self, *, context: ssl.SSLContext | None = None) -> tuple[int, bytes]:
        self.events.append(("starttls", context is not None))
        if self.fail_at == "starttls" and self.fail_exc is not None:
            raise self.fail_exc
        return (220, b"Ready to start TLS")

    def login(self, user: str, password: str) -> tuple[int, bytes]:
        self.events.append(("login", (user, len(password))))
        if self.fail_at == "auth" and self.fail_exc is not None:
            raise self.fail_exc
        return (235, b"Authentication successful")

    def send_message(self, message: EmailMessage) -> dict[str, tuple[int, bytes]]:
        self.events.append(("send_message", message))
        if self.fail_at == "send_message" and self.fail_exc is not None:
            raise self.fail_exc
        return dict(self.refused_map)


# --- 1. Settings, provider precedence & startup diagnostics -----------------


def test_eea_doc_mail_settings_precedence_and_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only EEA_DOC_MAIL_* env vars configure document mail; account SMTP/CF never leak."""
    monkeypatch.setenv("SMTP_HOST", "smtp.account-only.example")
    monkeypatch.setenv("MAIL_FROM", "no-reply@myntos.no")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-token")
    monkeypatch.delenv("EEA_DOC_MAIL_SMTP_HOST", raising=False)
    monkeypatch.delenv("EEA_DOC_MAIL_HTTP_URL", raising=False)

    empty = EeaDocMailSettings()
    assert not is_eea_doc_mail_configured(empty)
    assert eea_doc_mail_provider(empty) == "none"

    blank = EeaDocMailSettings(
        eea_doc_mail_smtp_host="   ",
        eea_doc_mail_smtp_from="   ",
        eea_doc_mail_http_url="  ",
        eea_doc_mail_http_api_key="   ",
    )
    assert eea_doc_mail_provider(blank) == "none"

    http_only = EeaDocMailSettings(
        eea_doc_mail_http_url="https://relay.eea.eu/v1/send",
        eea_doc_mail_api_key="secret-token",
        eea_doc_mail_from="faktura@post.myntos.no",
    )
    assert eea_doc_mail_provider(http_only) == "http"
    assert http_only.effective_http_from == "faktura@post.myntos.no"
    assert http_only.effective_http_api_key == "secret-token"

    both = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.eu",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
        eea_doc_mail_http_url="https://relay.eea.eu/v1/send",
        eea_doc_mail_http_api_key="secret-token",
    )
    assert eea_doc_mail_provider(both) == "smtp"


def test_startup_status_logs_transport_and_warns_on_incomplete_auth(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Startup diagnostics report provider/host/port/tls without leaking passwords."""
    secret_pw = "super-secret-smtp-password-xyz"
    with caplog.at_level(logging.INFO, logger="myntos.core.doc_mail"):
        log_eea_doc_mail_startup_status(EeaDocMailSettings())
        log_eea_doc_mail_startup_status(
            EeaDocMailSettings(
                eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
                eea_doc_mail_smtp_port=587,
                eea_doc_mail_smtp_username="user-only",
                eea_doc_mail_smtp_from="faktura@post.myntos.no",
            )
        )
        log_eea_doc_mail_startup_status(
            EeaDocMailSettings(
                eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
                eea_doc_mail_smtp_port=587,
                eea_doc_mail_smtp_username="project-id",
                eea_doc_mail_smtp_password=secret_pw,
                eea_doc_mail_smtp_from="faktura@post.myntos.no",
            )
        )
        log_eea_doc_mail_startup_status(
            EeaDocMailSettings(
                eea_doc_mail_http_url="https://mail.eea-relay.no/send",
                eea_doc_mail_http_api_key=secret_pw,
                eea_doc_mail_http_from="faktura@post.myntos.no",
            )
        )

    messages = [r.getMessage() for r in caplog.records if r.name == "myntos.core.doc_mail"]
    assert any("provider=none" in m for m in messages)
    assert any(
        "provider=smtp host=smtp.tem.scw.cloud port=587 tls=True auth=True" in m for m in messages
    )
    assert any("credentials incomplete" in m for m in messages)
    assert any("provider=http host=mail.eea-relay.no" in m for m in messages)
    assert all(secret_pw not in m for m in messages)


# --- 2. MIME structure, Norwegian encoding & header safety ------------------


def test_mime_combines_text_html_cid_logo_pdf_bcc_and_norwegian_headers() -> None:
    """Full MIME tree builds mixed > alternative(plain, related(html, image)) + pdf."""
    logo_bytes = _make_png()
    pdf_bytes = b"%PDF-1.4\n%test invoice payload\n%%EOF\n"
    msg = build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Østfold Rør & Varme, AS\r\nBcc: evil@attacker.no",
        recipient_email="kunde@sorvindu.no",
        subject="Faktura 2027-0001 - Østfold Rør & Varme\nInjected: yes",
        text_body="Faktura 2027-0001\nBeløp: 9 596,25 kr",
        html_body=f'<html><body><img src="cid:{EMAIL_LOGO_CONTENT_ID}">9 596,25 kr</body></html>',
        reply_to="post@ostfold-ror.no",
        bcc_email="kopi@ostfold-ror.no",
        attachments=[DocumentAttachment(filename="faktura-2027-0001.pdf", data=pdf_bytes)],
        inline_images=[
            InlineImage(
                content_id=EMAIL_LOGO_CONTENT_ID,
                filename="firmalogo.png",
                data=logo_bytes,
                content_type="image/png",
            )
        ],
    )

    assert msg.get_content_type() == "multipart/mixed"
    assert "evil@attacker.no" not in str(msg["Bcc"])
    assert str(msg["To"]) == "kunde@sorvindu.no"
    assert str(msg["Bcc"]) == "kopi@ostfold-ror.no"
    assert str(msg["Reply-To"]) == "post@ostfold-ror.no"
    assert "\n" not in str(msg["Subject"])
    assert "\r" not in str(msg["Subject"])
    assert msg["Message-ID"] and "@post.myntos.no>" in str(msg["Message-ID"])

    content_types = [part.get_content_type() for part in msg.walk()]
    assert "multipart/mixed" in content_types
    assert "multipart/alternative" in content_types
    assert "multipart/related" in content_types
    assert "text/plain" in content_types
    assert "text/html" in content_types
    assert "image/png" in content_types
    assert "application/pdf" in content_types

    pdf_parts = [p for p in msg.walk() if p.get_content_type() == "application/pdf"]
    assert len(pdf_parts) == 1
    assert pdf_parts[0].get_filename() == "faktura-2027-0001.pdf"
    assert pdf_parts[0].get_payload(decode=True) == pdf_bytes

    img_parts = [p for p in msg.walk() if p.get_content_type() == "image/png"]
    assert len(img_parts) == 1
    assert img_parts[0].get("Content-ID") == f"<{EMAIL_LOGO_CONTENT_ID}>"
    assert img_parts[0].get_payload(decode=True) == logo_bytes


@pytest.mark.parametrize(
    "bad_addr",
    [
        "",
        "   ",
        "not-an-email",
        "a@b@c.no",
        "a@localhost",
        "a@.no",
        "a@domain..no",
        "a@domain.no,b@domain.no",
        "a@domain.no\r\nBcc: c@domain.no",
        "a\x00@domain.no",
        "Ola <ola@domain.no>",
    ],
)
def test_mime_rejects_malformed_addresses_across_all_fields(bad_addr: str) -> None:
    with pytest.raises(InvalidPortalRequestError):
        build_document_mime_message(
            sender_email="faktura@post.myntos.no",
            sender_name="Firma AS",
            recipient_email=bad_addr,
            subject="Faktura 1",
            text_body="Hei",
        )
    if bad_addr:
        with pytest.raises(InvalidPortalRequestError):
            build_document_mime_message(
                sender_email="faktura@post.myntos.no",
                sender_name="Firma AS",
                recipient_email="ok@kunde.no",
                reply_to=bad_addr,
                subject="Faktura 1",
                text_body="Hei",
            )
    if bad_addr.strip():
        with pytest.raises(InvalidPortalRequestError):
            build_document_mime_message(
                sender_email="faktura@post.myntos.no",
                sender_name="Firma AS",
                recipient_email="ok@kunde.no",
                bcc_email=bad_addr,
                subject="Faktura 1",
                text_body="Hei",
            )


def test_mime_deduplicates_bcc_matching_recipient_case_insensitively() -> None:
    msg = build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Firma AS",
        recipient_email="Kunde@Sorvindu.no",
        bcc_email="kunde@sorvindu.no",
        subject="Faktura 1",
        text_body="Hei",
    )
    assert msg.get("Bcc") is None


# --- 3. Real _deliver_smtp protocol paths & partial refusal logging --------


def test_deliver_smtp_port_587_starttls_sequence(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        smtplib,
        "SMTP",
        lambda host, port, timeout=15.0: _FakeSmtpClient(
            host, port, timeout=timeout, events=events
        ),
    )
    settings = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
        eea_doc_mail_smtp_port=587,
        eea_doc_mail_smtp_username="proj-id",
        eea_doc_mail_smtp_password="pw-value",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
        eea_doc_mail_smtp_use_tls=True,
    )
    msg = build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Lindeman Technologies AS",
        recipient_email="mottaker@sorvindu.no",
        bcc_email="kopi@lindemantechnologies.no",
        subject="Faktura 2027-0001",
        text_body="Hei",
    )
    refused = doc_mail._deliver_smtp(msg, settings)
    assert refused is None
    assert [e[0] for e in events] == [
        "connect",
        "ehlo",
        "starttls",
        "ehlo",
        "login",
        "send_message",
        "close",
    ]
    assert events[0][1] == ("smtp.tem.scw.cloud", 587, False)
    assert events[2][1] is True
    assert events[4][1] == ("proj-id", len("pw-value"))


def test_deliver_smtp_port_465_uses_implicit_ssl_without_starttls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        smtplib,
        "SMTP_SSL",
        lambda host, port, timeout=15.0, context=None: _FakeSmtpClient(
            host, port, timeout=timeout, context=context, ssl_mode=True, events=events
        ),
    )
    settings = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
        eea_doc_mail_smtp_port=465,
        eea_doc_mail_smtp_username="proj-id",
        eea_doc_mail_smtp_password="pw-value",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
        eea_doc_mail_smtp_use_tls=True,
    )
    msg = build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Lindeman Technologies AS",
        recipient_email="mottaker@sorvindu.no",
        subject="Faktura 2027-0001",
        text_body="Hei",
    )
    doc_mail._deliver_smtp(msg, settings)
    assert [e[0] for e in events] == ["connect", "login", "send_message", "close"]
    assert events[0][1] == ("smtp.tem.scw.cloud", 465, True)


def test_deliver_smtp_port_2465_uses_implicit_ssl_and_pre_data_retry_semantics(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Transient pre-DATA stalls retry once safely; DATA and auth failures never retry."""
    attempts = {"count": 0}

    class _StageSmtp(_FakeSmtpClient):
        def mail(self, _sender: str) -> tuple[int, bytes]:
            if self.fail_at == "mail_from" and self.fail_exc is not None:
                raise self.fail_exc
            return (250, b"OK")

        def rcpt(self, _recip: str) -> tuple[int, bytes]:
            return (250, b"OK")

        def data(self, _payload: bytes) -> tuple[int, bytes]:
            if self.fail_at == "data" and self.fail_exc is not None:
                raise self.fail_exc
            return (250, b"OK")

        def send_message(self, message: EmailMessage) -> dict[str, tuple[int, bytes]]:
            self.mail("faktura@post.myntos.no")
            self.rcpt("mottaker@sorvindu.no")
            self.data(b"raw")
            return super().send_message(message)

    def _ssl_factory(
        host: str, port: int, timeout: float = 20.0, context: ssl.SSLContext | None = None
    ) -> _StageSmtp:
        attempts["count"] += 1
        fail_at = "mail_from" if attempts["count"] == 1 else None
        return _StageSmtp(
            host,
            port,
            timeout=timeout,
            context=context,
            ssl_mode=True,
            fail_at=fail_at,
            fail_exc=smtplib.SMTPServerDisconnected(
                "Connection unexpectedly closed: The read operation timed out"
            ),
        )

    monkeypatch.setattr(smtplib, "SMTP_SSL", _ssl_factory)
    settings = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.tem.scaleway.com",
        eea_doc_mail_smtp_port=2465,
        eea_doc_mail_smtp_username="proj-id",
        eea_doc_mail_smtp_password="pw-value",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
        eea_doc_mail_smtp_use_tls=True,
    )
    msg = build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Lindeman Technologies AS",
        recipient_email="mottaker@sorvindu.no",
        subject="Faktura 2027-0001",
        text_body="Hei",
    )

    with caplog.at_level(logging.WARNING, logger="myntos.core.doc_mail"):
        refused = doc_mail._deliver_smtp(msg, settings)
    assert refused is None
    assert attempts["count"] == 2
    assert any(
        "retrying once on fresh connection" in r.getMessage()
        and "stage=mail_from" in r.getMessage()
        for r in caplog.records
    )

    # A timeout at DATA must NEVER retry (zero duplicate-invoice risk).
    data_attempts = {"count": 0}

    def _data_timeout_factory(
        host: str, port: int, timeout: float = 20.0, context: ssl.SSLContext | None = None
    ) -> _StageSmtp:
        data_attempts["count"] += 1
        return _StageSmtp(
            host,
            port,
            timeout=timeout,
            context=context,
            ssl_mode=True,
            fail_at="data",
            fail_exc=TimeoutError("read timed out"),
        )

    monkeypatch.setattr(smtplib, "SMTP_SSL", _data_timeout_factory)
    with pytest.raises(doc_mail._SmtpStageError) as exc_info:
        doc_mail._deliver_smtp(msg, settings)
    assert data_attempts["count"] == 1
    assert exc_info.value.stage == "data"

    # An authentication error (535) must NEVER retry.
    auth_attempts = {"count": 0}

    def _auth_fail_factory(
        host: str, port: int, timeout: float = 20.0, context: ssl.SSLContext | None = None
    ) -> _StageSmtp:
        auth_attempts["count"] += 1
        return _StageSmtp(
            host,
            port,
            timeout=timeout,
            context=context,
            ssl_mode=True,
            fail_at="auth",
            fail_exc=smtplib.SMTPAuthenticationError(535, b"Invalid credentials"),
        )

    monkeypatch.setattr(smtplib, "SMTP_SSL", _auth_fail_factory)
    with pytest.raises(doc_mail._SmtpStageError) as auth_exc:
        doc_mail._deliver_smtp(msg, settings)
    assert auth_attempts["count"] == 1
    assert auth_exc.value.stage == "auth"


def test_deliver_smtp_blocks_reserved_domains_even_with_display_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Display names around reserved domains must never slip past non_deliverable_reason."""

    def _never_open(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("SMTP socket must never open for reserved domains")

    monkeypatch.setattr(smtplib, "SMTP", _never_open)
    settings = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
    )

    msg_to = EmailMessage()
    msg_to["From"] = "faktura@post.myntos.no"
    msg_to["To"] = "Ola Nordmann <ola@example.com>"
    msg_to["Subject"] = "Test"
    msg_to.set_content("Hei")
    with pytest.raises(RuntimeError, match="blocked: reserved or placeholder"):
        doc_mail._deliver_smtp(msg_to, settings)

    msg_bcc = EmailMessage()
    msg_bcc["From"] = "faktura@post.myntos.no"
    msg_bcc["To"] = "kunde@sorvindu.no"
    msg_bcc["Bcc"] = "Blindkopi <kopi@test.no>"
    msg_bcc["Subject"] = "Test"
    msg_bcc.set_content("Hei")
    with pytest.raises(RuntimeError, match="blocked: reserved or placeholder"):
        doc_mail._deliver_smtp(msg_bcc, settings)


async def test_send_document_email_logs_partial_bcc_refusal_without_pii(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When To succeeds but Bcc is refused by SMTP, warn with counts/codes only (zero PII)."""
    reg = register(client, email="partial-refusal@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Partial Refusal AS")["id"]

    secret_bcc = "bad.blindkopi@lindemantechnologies.no"
    monkeypatch.setattr(
        smtplib,
        "SMTP",
        lambda host, port, timeout=15.0: _FakeSmtpClient(
            host,
            port,
            timeout=timeout,
            refused_map={secret_bcc: (550, b"5.1.1 Mailbox unavailable")},
        ),
    )
    settings = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
        eea_doc_mail_smtp_port=587,
        eea_doc_mail_smtp_username="user",
        eea_doc_mail_smtp_password="pw",
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
    )

    sessions = _sessions_of(client)
    with caplog.at_level(logging.INFO, logger="myntos.core.doc_mail"):
        async with sessions() as db:
            result = await send_document_email(
                db,
                company_id=company_id,
                document_kind="faktura",
                document_ref_id=42,
                recipient_email="kunde@sorvindu.no",
                bcc_email=secret_bcc,
                reply_to="post@lindemantechnologies.no",
                subject="Faktura 42",
                text_body="Hei",
                settings=settings,
            )
            await db.commit()

    assert result.sent is True
    assert result.partial_refusals == 1
    assert result.log.status is DocumentEmailStatus.SENDT

    doc_records = [r for r in caplog.records if r.name == "myntos.core.doc_mail"]
    warn_msgs = [r.getMessage() for r in doc_records if r.levelno == logging.WARNING]
    info_msgs = [r.getMessage() for r in doc_records if r.levelno == logging.INFO]
    assert any("refused_count=1" in m and "smtp_codes=[550]" in m for m in warn_msgs)
    assert any("partial_refusals=1" in m and "has_bcc=True" in m for m in info_msgs)
    for rec in doc_records:
        assert secret_bcc not in rec.getMessage()
        assert "kunde@sorvindu.no" not in rec.getMessage()


# --- 4. Failure classification, zero-PII & ErrorRecorder fingerprinting -----


@pytest.mark.parametrize(
    ("fail_at", "exc", "expected_cat", "expected_code", "expect_exc_info"),
    [
        (
            "auth",
            smtplib.SMTPAuthenticationError(535, b"5.7.8 Auth failed for secret.to@kunde.no"),
            "smtp_auth_failed",
            535,
            False,
        ),
        (
            "send_message",
            smtplib.SMTPRecipientsRefused({"secret.to@kunde.no": (550, b"5.1.1 User unknown")}),
            "smtp_recipients_refused",
            550,
            False,
        ),
        (
            "send_message",
            smtplib.SMTPSenderRefused(553, b"Bad sender", "faktura@post.myntos.no"),
            "smtp_sender_refused",
            553,
            False,
        ),
        (
            "send_message",
            smtplib.SMTPDataError(554, b"Message rejected for <secret.to@kunde.no>"),
            "smtp_data_refused",
            554,
            False,
        ),
        (
            "connect",
            smtplib.SMTPConnectError(421, b"Too many connections"),
            "smtp_connect_failed",
            421,
            True,
        ),
        (
            "send_message",
            smtplib.SMTPServerDisconnected("Connection closed unexpectedly"),
            "smtp_disconnected",
            None,
            True,
        ),
        (
            "send_message",
            smtplib.SMTPServerDisconnected(
                "Connection unexpectedly closed: The read operation timed out"
            ),
            "smtp_timeout",
            None,
            True,
        ),
        (
            "starttls",
            ssl.SSLError("CERTIFICATE_VERIFY_FAILED"),
            "smtp_tls_error",
            None,
            True,
        ),
        (
            "connect",
            TimeoutError("timed out"),
            "smtp_timeout",
            None,
            True,
        ),
    ],
)
async def test_smtp_failure_classification_logging_and_error_recorder_zero_pii(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    fail_at: str,
    exc: Exception,
    expected_cat: str,
    expected_code: int | None,
    expect_exc_info: bool,
) -> None:
    """Every SMTP error class logs structured stage/category/code and zero PII into /drift/."""
    reg = register(client, email=f"err-{expected_cat}@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name=f"Err {expected_cat} AS")["id"]
    secret_recipient = "secret.to@kunde.no"
    secret_pw = "never-log-this-pw-999"

    monkeypatch.setattr(
        smtplib,
        "SMTP",
        lambda host, port, timeout=15.0: _FakeSmtpClient(
            host, port, timeout=timeout, fail_at=fail_at, fail_exc=exc
        ),
    )
    settings = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.tem.scw.cloud",
        eea_doc_mail_smtp_port=587,
        eea_doc_mail_smtp_username="proj-id",
        eea_doc_mail_smtp_password=secret_pw,
        eea_doc_mail_smtp_from="faktura@post.myntos.no",
    )

    sessions = _sessions_of(client)
    with caplog.at_level(logging.ERROR, logger="myntos.core.doc_mail"):
        async with sessions() as db:
            result = await send_document_email(
                db,
                company_id=company_id,
                document_kind="faktura",
                document_ref_id=7,
                recipient_email=secret_recipient,
                subject="Konfidensiell Faktura 7",
                text_body="Hei",
                settings=settings,
            )
            await db.commit()

    assert result.sent is False
    assert result.log.status is DocumentEmailStatus.FEILET
    assert result.error is not None

    error_records = [
        r for r in caplog.records if r.name == "myntos.core.doc_mail" and r.levelno == logging.ERROR
    ]
    assert len(error_records) == 1
    rec = error_records[0]
    rendered = rec.getMessage()
    assert f"category={expected_cat}" in rendered
    assert f"stage={fail_at}" in rendered
    assert f"status_code={expected_code}" in rendered
    assert secret_recipient not in rendered
    assert secret_pw not in rendered
    assert "Konfidensiell" not in rendered
    assert (rec.exc_info is not None) is expect_exc_info

    # Verify ErrorRecorder.boil_down creates a clean, zero-PII /drift/ occurrence.
    occ = boil_down(rec)
    assert occ.logger == "myntos.core.doc_mail"
    assert secret_recipient not in occ.template
    assert secret_pw not in occ.template
    assert "Konfidensiell" not in occ.template


async def test_http_relay_includes_reply_to_strips_bcc_from_mime_and_logs_failures(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """HTTP relay sends reply_to + bcc in JSON, strips Bcc from wire MIME, and classifies errors."""
    reg = register(client, email="http-relay-deep@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="HTTP Relay Deep AS")["id"]

    seen_payloads: list[dict[str, Any]] = []
    next_status = {"code": 202, "timeout": False}

    def _handler(request: httpx.Request) -> httpx.Response:
        if next_status["timeout"]:
            raise httpx.ReadTimeout("relay timed out", request=request)
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(next_status["code"], json={"ok": next_status["code"] < 400})

    monkeypatch.setattr(
        doc_mail,
        "_http_client",
        lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(_handler)),
    )
    settings = EeaDocMailSettings(
        eea_doc_mail_http_url="https://mail.eea-relay.eu/send",
        eea_doc_mail_http_api_key="relay-secret-key",
        eea_doc_mail_http_from="faktura@post.myntos.no",
    )

    sessions = _sessions_of(client)
    async with sessions() as db:
        ok = await send_document_email(
            db,
            company_id=company_id,
            document_kind="faktura",
            document_ref_id=10,
            recipient_email="kunde@sorvindu.no",
            reply_to="post@lindemantechnologies.no",
            bcc_email="arkiv@lindemantechnologies.no",
            subject="Faktura 10",
            text_body="Tekst",
            html_body="<p>HTML</p>",
            attachments=[DocumentAttachment(filename="f10.pdf", data=b"%PDF-1.4")],
            inline_images=[InlineImage(content_id="logo@myntos.no", filename="l.jpg", data=b"JPG")],
            settings=settings,
        )
        await db.commit()

    assert ok.sent is True
    assert ok.provider == "http"
    assert len(seen_payloads) == 1
    body = seen_payloads[0]
    assert body["reply_to"] == "post@lindemantechnologies.no"
    assert body["bcc"] == ["arkiv@lindemantechnologies.no"]
    assert "arkiv@lindemantechnologies.no" not in body["mime_message"]
    assert base64.b64decode(body["attachments"][0]["content_base64"]) == b"%PDF-1.4"
    assert body["inline_images"][0]["content_id"] == "logo@myntos.no"

    # HTTP 502 error logs structured status_code without exc_info.
    next_status["code"] = 502
    with caplog.at_level(logging.ERROR, logger="myntos.core.doc_mail"):
        async with sessions() as db:
            bad_status = await send_document_email(
                db,
                company_id=company_id,
                document_kind="faktura",
                document_ref_id=11,
                recipient_email="kunde@sorvindu.no",
                subject="Faktura 11",
                text_body="Tekst",
                settings=settings,
            )
            await db.commit()
    assert bad_status.sent is False
    assert bad_status.error == "HTTP 502"
    rec_502 = [r for r in caplog.records if "http_status_error" in r.getMessage()][-1]
    assert "status_code=502" in rec_502.getMessage()
    assert rec_502.exc_info is None

    # HTTP ReadTimeout logs http_timeout WITH exc_info.
    next_status["timeout"] = True
    with caplog.at_level(logging.ERROR, logger="myntos.core.doc_mail"):
        async with sessions() as db:
            timed_out = await send_document_email(
                db,
                company_id=company_id,
                document_kind="faktura",
                document_ref_id=12,
                recipient_email="kunde@sorvindu.no",
                subject="Faktura 12",
                text_body="Tekst",
                settings=settings,
            )
            await db.commit()
    assert timed_out.sent is False
    rec_to = [r for r in caplog.records if "http_timeout" in r.getMessage()][-1]
    assert rec_to.exc_info is not None


async def test_send_document_email_fails_closed_when_not_configured(
    client: TestClient,
) -> None:
    reg = register(client, email="unconf-docmail@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Unconf Mail AS")["id"]
    sessions = _sessions_of(client)
    async with sessions() as db:
        with pytest.raises(DocumentMailNotConfiguredError):
            await send_document_email(
                db,
                company_id=company_id,
                document_kind="faktura",
                document_ref_id=1,
                recipient_email="kunde@sorvindu.no",
                subject="Faktura 1",
                text_body="Hei",
                settings=EeaDocMailSettings(),
            )


# --- 5. Exhaustive 100-combo HTMLParser & XSS audit of portal_email ---------


def test_compose_email_bodies_all_100_style_logo_lang_reply_combos_valid_html() -> None:
    """All 5 styles x 5 logo layouts x 2 languages x 2 reply states parse with zero broken attrs."""
    checked = 0
    for style in PdfStyle:
        for layout in EmailLogoLayout:
            for lang in ("nb", "en"):
                for reply_to in (None, "post@lindemantechnologies.no"):
                    text_body, html_body = compose_email_bodies(
                        heading="Faktura 2027-0001" if lang == "nb" else "Invoice 2027-0001",
                        seller_name='Østfold <Rør> & "Varme" AS',
                        summary_lines=[
                            "Beløp: 9 596,25 kr" if lang == "nb" else "Amount: NOK 9 596,25",
                            "Forfallsdato: 15. jan. 2027"
                            if lang == "nb"
                            else "Due date: 15 Jan 2027",
                            "Kontonummer: 1520.34.91244"
                            if lang == "nb"
                            else "Account number: 1520.34.91244",
                            "KID: 9013260337",
                        ],
                        custom_message="Hei <script>alert(1)</script> & velkommen!",
                        portal_url="https://myntos.no/vis-dokument/#token=eksempel",
                        language=lang,
                        reply_to=reply_to,
                        style=style,
                        logo_src=f"cid:{EMAIL_LOGO_CONTENT_ID}"
                        if layout is not EmailLogoLayout.NONE
                        else None,
                        logo_layout=layout,
                        logo_width_px=180,
                        logo_height_px=54,
                    )
                    assert "<script>" not in html_body
                    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_body
                    assert 'name="color-scheme" content="light"' in html_body
                    assert "9 596,25" in text_body

                    auditor = _HtmlAttrAuditor()
                    auditor.feed(html_body)

                    # Every tag with style must have intact font-family (no quote truncation).
                    for tag, attrs in auditor.tags:
                        # Stray fragments from broken quotes would appear as weird attr names.
                        for attr_name in attrs:
                            assert "'" not in attr_name, f"Broken attr {attr_name!r} on <{tag}>"
                            assert "," not in attr_name, f"Broken attr {attr_name!r} on <{tag}>"
                            assert ";" not in attr_name, f"Broken attr {attr_name!r} on <{tag}>"

                    body_attrs = next(a for t, a in auditor.tags if t == "body")
                    assert set(body_attrs) == {"style"}
                    body_style = body_attrs["style"] or ""
                    assert "sans-serif" in body_style or "serif" in body_style
                    assert "color:" in body_style

                    h1_attrs = next(a for t, a in auditor.tags if t == "h1")
                    assert set(h1_attrs) == {"style"}
                    assert "font-variant-numeric:lining-nums tabular-nums" in (
                        h1_attrs["style"] or ""
                    )

                    cta_attrs = next(a for t, a in auditor.tags if t == "a")
                    assert set(cta_attrs) == {"href", "style"}

                    numeric_cells = [
                        a.get("style") or ""
                        for t, a in auditor.tags
                        if t == "td"
                        and a.get("align") == "right"
                        and "lining-nums tabular-nums" in (a.get("style") or "")
                    ]
                    assert len(numeric_cells) == 4
                    for cell_style in numeric_cells:
                        assert "sans-serif" in cell_style
                    checked += 1

    assert checked == 100


# --- 6. Active env_file loading & white-label brand isolation ---------------


def test_get_eea_doc_mail_settings_honors_myntos_env_file_and_test_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``get_eea_doc_mail_settings`` loads ``MYNTOS_ENV_FILE`` when env_file loading is enabled."""
    for key in (
        "EEA_DOC_MAIL_SMTP_HOST",
        "EEA_DOC_MAIL_SMTP_PORT",
        "EEA_DOC_MAIL_SMTP_FROM",
        "EEA_DOC_MAIL_SMTP_FROM_NAME",
        "EEA_DOC_MAIL_HTTP_URL",
        "EEA_DOC_MAIL_HTTP_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    sibling_env = tmp_path / ".env"
    sibling_env.write_text(
        "EEA_DOC_MAIL_SMTP_HOST=smtp.sibling.example\n"
        "EEA_DOC_MAIL_SMTP_PORT=2465\n"
        "EEA_DOC_MAIL_SMTP_FROM=faktura@post.sibling.example\n"
        "EEA_DOC_MAIL_SMTP_FROM_NAME=Sibling Brand\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MYNTOS_ENV_FILE", str(sibling_env))

    # In pytest isolation (Settings.model_config["env_file"] is None), no .env is read from disk.
    assert Settings.model_config.get("env_file") is None
    isolated = get_eea_doc_mail_settings()
    assert not is_eea_doc_mail_configured(isolated)
    assert isolated.eea_doc_mail_smtp_host is None

    # When env_file loading is active (production / dev), active_env_files() loads sibling .env.
    monkeypatch.setitem(Settings.model_config, "env_file", (sibling_env,))
    loaded = get_eea_doc_mail_settings()
    assert is_eea_doc_mail_configured(loaded)
    assert eea_doc_mail_provider(loaded) == "smtp"
    assert loaded.eea_doc_mail_smtp_host == "smtp.sibling.example"
    assert loaded.eea_doc_mail_smtp_port == 2465
    assert loaded.effective_smtp_from == "faktura@post.sibling.example"
    assert loaded.eea_doc_mail_smtp_from_name == "Sibling Brand"


def test_doc_mail_and_faktura_brand_helpers_respect_custom_brand_config(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Doc mail, logo CID, sample PDF, KID compliance, recurring preview & purreplan use brand."""
    # Default brand preserves exact Myntos defaults and English translation parity.
    assert EMAIL_LOGO_CONTENT_ID == "company-logo@myntos.no"
    assert email_logo_content_id() == "company-logo@myntos.no"
    default_err = DocumentMailNotConfiguredError()
    assert "midlertidig utilgjengelig" in str(default_err)
    assert "EEA_DOC_MAIL_" not in str(default_err)
    assert ".env" not in str(default_err)
    default_err_en = translate_error_detail(
        "document_mail_not_configured", str(default_err), language="en"
    )
    assert "Email delivery of documents is temporarily unavailable" in default_err_en

    custom_brand = ext.BrandConfig(
        name="TestBrand",
        website_url="https://www.testbrand.example",
        contact_email="kontakt@testbrand.example",
    )
    monkeypatch.setattr(ext, "brand", lambda: custom_brand)

    # 1. doc_mail not-configured message (nb + en), settings fallback, and MIME From fallback.
    custom_err = DocumentMailNotConfiguredError()
    assert "midlertidig utilgjengelig" in str(custom_err)
    assert "Myntos" not in str(custom_err)
    custom_err_en = translate_error_detail(
        "document_mail_not_configured", str(custom_err), language="en"
    )
    assert "Email delivery of documents is temporarily unavailable" in custom_err_en
    assert "Myntos" not in custom_err_en

    default_settings = EeaDocMailSettings()
    assert default_settings.eea_doc_mail_smtp_from_name == "TestBrand"
    blank_name_settings = EeaDocMailSettings(eea_doc_mail_smtp_from_name="   ")
    assert blank_name_settings.eea_doc_mail_smtp_from_name == "TestBrand"
    msg = build_document_mime_message(
        sender_email="faktura@post.testbrand.example",
        sender_name="   ",
        recipient_email="kunde@sorvindu.no",
        subject="Faktura 1",
        text_body="Hei",
    )
    assert "TestBrand" in str(msg["From"])
    assert "Myntos" not in str(msg["From"])

    # 2. Inline company logo CID derives domain from active_brand().website_url.
    assert email_logo_content_id() == "company-logo@testbrand.example"

    # 3. Sample invoice PDF note uses active brand in both nb and en.
    fake_company = Company(
        id=1,
        organization_id=1,
        name="Testkunde AS",
        orgnr="910000004",
        vat_registered=True,
    )
    sample_nb = build_sample_document(
        fake_company,
        style=PdfStyle.STANDARD,
        language="nb",
        issue_date=date(2026, 12, 19),
    )
    sample_en = build_sample_document(
        fake_company,
        style=PdfStyle.STANDARD,
        language="en",
        issue_date=date(2026, 12, 19),
    )
    assert sample_nb.note and "TestBrand" in sample_nb.note and "Myntos" not in sample_nb.note
    assert sample_en.note and "TestBrand" in sample_en.note and "Myntos" not in sample_en.note

    # 4. Payment compliance invalid KID warning uses active brand in both nb and en.
    bad_kid_doc = SalesDocument(
        company_id=1,
        payment_reference="1234567",
        payment_reference_auto=False,
        currency_code="NOK",
        seller_country="NO",
        buyer_country="NO",
    )
    tok_nb = _current_lang.set("nb")
    try:
        violations_nb = _check_payment_reference(bad_kid_doc)
    finally:
        _current_lang.reset(tok_nb)
    assert any("la TestBrand sette det" in v.message for v in violations_nb)
    assert all("Myntos" not in v.message for v in violations_nb)
    tok_en = _current_lang.set("en")
    try:
        violations_en = _check_payment_reference(bad_kid_doc)
    finally:
        _current_lang.reset(tok_en)
    assert any("let TestBrand generate it" in v.message for v in violations_en)
    assert all("Myntos" not in v.message for v in violations_en)

    # 5. Recurring preview copy & mass_purring agent guard use active brand in nb and en.
    reg = register(client, email="brand-check@example.no")
    verify_latest_email(client, email="brand-check@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Brand Check AS")["id"]
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "orgnr": "910000012"},
    )
    assert party.status_code == 201, party.text
    party_id = party.json()["id"]

    preview_payload = {
        "party_id": party_id,
        "title": "Drift",
        "interval": "maanedlig",
        "next_issue_date": "2027-01-15",
        "automation_mode": "auto_utkast",
        "delivery_channel": "ingen",
        "lines": [
            {
                "description": "Drift",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    }
    for lang, expected_summary in (
        ("nb", "Automatisk utkast: TestBrand oppretter"),
        ("en", "Automatic draft: TestBrand creates"),
    ):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
            json=preview_payload,
            headers={"Accept-Language": lang},
        )
        assert resp.status_code == 200, resp.text
        summary = resp.json()["delivery"]["summary"]
        assert expected_summary in summary
        assert "Myntos" not in summary

    ingen_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json={**preview_payload, "automation_mode": "auto_send", "delivery_channel": "ingen"},
        headers={"Accept-Language": "nb"},
    )
    assert ingen_nb.status_code == 200, ingen_nb.text
    ingen_warnings = ingen_nb.json()["delivery"]["warnings"]
    assert any("fra TestBrand." in w for w in ingen_warnings)
    assert all("Myntos" not in w for w in ingen_warnings)

    # 6. Outbound portal invoice email embeds inline logo under the active brand CID.
    captured_msgs: list[EmailMessage] = []

    def _capture_smtp(msg: EmailMessage, _settings: EeaDocMailSettings) -> None:
        captured_msgs.append(msg)

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.testbrand.example")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.testbrand.example")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", _capture_smtp)
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/logo",
            files={"file": ("logo.png", _make_png(), "image/png")},
        ).status_code
        == 200
    )
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text
    today = date.today()
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "document_type": "faktura",
            "buyer_name": "Kunde AS",
            "buyer_orgnr": "910000012",
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "buyer_country": "NO",
            "buyer_is_business": True,
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "due_date": (today + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_code": "EA",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    issued = write(
        client, "POST", f"/api/v1/companies/{cid}/faktura/{draft.json()['id']}/utsted", json={}
    )
    assert issued.status_code == 201, issued.text
    sent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": issued.json()["id"],
            "recipient_email": "kunde@sorvindu.no",
        },
    )
    assert sent.status_code == 201, sent.text
    assert len(captured_msgs) == 1
    html_parts = [p for p in captured_msgs[0].walk() if p.get_content_type() == "text/html"]
    assert html_parts
    html_content = html_parts[0].get_content()
    assert 'src="cid:company-logo@testbrand.example"' in html_content
    assert "company-logo@myntos.no" not in html_content
    img_parts = [p for p in captured_msgs[0].walk() if p.get_content_maintype() == "image"]
    assert len(img_parts) == 1
    assert img_parts[0].get("Content-ID") == "<company-logo@testbrand.example>"

    # Mass purring agent-key rule 5 refusal uses active brand in both nb and en.
    assert (
        write(
            client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True}
        ).status_code
        == 200
    )
    key_made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Purring Brand Guard", "scopes": ["read", "write"]},
    )
    assert key_made.status_code == 201, key_made.text
    tokens = agent_tokens(client, key_made.json()["connection_key"])
    purre_body = {
        "enabled": True,
        "reminder_days_after_due": 7,
        "purring_days_after_due": 15,
        "inkassovarsel_days_after_due": 30,
        "include_default_interest": True,
        "auto_email_via_eea": True,
    }
    for lang, expected_phrase in (
        ("nb", "selv i TestBrand."),
        ("en", "themselves in TestBrand."),
    ):
        purre_resp = client.put(
            f"/api/v1/companies/{cid}/utsendelse/purreplan",
            json=purre_body,
            headers={
                "Authorization": f"Bearer {tokens['access_token']}",
                "Accept-Language": lang,
            },
        )
        assert purre_resp.status_code == 403, purre_resp.text
        detail = purre_resp.json()["detail"]
        assert expected_phrase in detail
        assert "Myntos" not in detail
