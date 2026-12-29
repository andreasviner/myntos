"""Regression tests for Pass 7 audit of ``be-core-infra`` (``src/myntos/core``)."""

from __future__ import annotations

import json
import logging
from email.message import EmailMessage
from email.policy import SMTP as SMTP_EMAIL_POLICY
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import doc_mail, doc_mail_reminders, mail, mail_guard
from myntos.core.config import Settings
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.faktura.portal_models import DocumentEmailKind, DocumentEmailStatus


class _FakeAsyncSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None


# --- 1. mail_guard.py: IDN normalization & surrogate-safe digests -------------


@pytest.mark.parametrize(
    "domain",
    [
        # Fullwidth Latin "example" + ASCII ".com" / ".no"
        "\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45.com",
        "sub.\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45.no",
        "example\u3002com",
        "foo.example\u3002no",
        # Fullwidth digits "127.0.0.1"
        "\uff11\uff12\uff17.\uff10.\uff10.\uff11",
    ],
)
def test_mail_guard_is_non_deliverable_domain_normalizes_idna_equivalents(domain: str) -> None:
    assert mail_guard.is_non_deliverable_domain(domain) is True


def test_mail_guard_is_non_deliverable_domain_allows_valid_norwegian_idn() -> None:
    assert mail_guard.is_non_deliverable_domain("østre-fjord.no") is False
    assert mail_guard.is_non_deliverable_domain("blåbær.no") is False


async def test_mail_guard_check_domain_deliverable_queries_normalized_wire_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    queried: list[str] = []

    async def _fake_resolve(domain: str) -> bool:
        queried.append(domain)
        return True

    monkeypatch.setattr(mail_guard, "_resolve_domain_deliverable", _fake_resolve)
    try:
        assert await mail_guard.check_domain_deliverable("ØSTRE-FJORD.NO.") is True
        assert await mail_guard.check_domain_deliverable("sß.no") is True
        assert await mail_guard.check_domain_deliverable("sss.no") is True
        assert queried == ["xn--stre-fjord-zcb.no", "sss.no"]
    finally:
        mail_guard.reset_mail_guard()


async def test_mail_guard_handles_lone_surrogates_without_unicode_encode_error() -> None:
    mail_guard.reset_mail_guard()
    cfg = Settings(mail_guard_enabled=True, mail_check_mx=False)
    try:
        decision = await mail_guard.guard_outbound_mail(
            recipient="ola@fjord-regnskap.no",
            subject="Faktura \ud800",
            settings=cfg,
        )
        assert decision.allowed is True
        mail_guard.record_recipient_bounce("ola\ud800@fjord-regnskap.no", settings=cfg)
        assert mail_guard.is_recipient_suppressed("ola\ud800@fjord-regnskap.no") is True
    finally:
        mail_guard.reset_mail_guard()


# --- 2. mail.py / doc_mail.py / doc_mail_reminders.py: C1 controls & surrogates


def test_header_safe_strips_c1_controls_and_lone_surrogates_while_keeping_norwegian() -> None:
    cleaned = mail._header_safe("Blåbær \x80\x9b[31m \ud800\udfff AS\u2028")
    assert "\x80" not in cleaned
    assert "\x9b" not in cleaned
    assert "\ud800" not in cleaned
    assert "\udfff" not in cleaned
    assert "\u2028" not in cleaned
    assert "Blåbær" in cleaned
    assert cleaned.endswith("AS")


@pytest.mark.parametrize(
    "bad_addr",
    [
        "ola\ud800@fjord-regnskap.no",
        "ola@fjord\ud800.no",
        "ola@fjord\x9b.no",
    ],
)
def test_validate_address_rejects_surrogates_and_c1_without_pii_leak(bad_addr: str) -> None:
    with pytest.raises(ValueError, match="invalid recipient email address") as exc_info:
        mail._validate_address(bad_addr)
    assert exc_info.value.__cause__ is None


async def test_cloudflare_mailer_doc_mail_and_reminders_survive_lone_surrogates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_guard.reset_mail_guard()
    db = cast(AsyncSession, _FakeAsyncSession())
    try:
        # 1. CloudflareMailer must serialize and send without raising UnicodeEncodeError.
        cf_payloads: list[dict[str, Any]] = []

        def _cf_handler(request: httpx.Request) -> httpx.Response:
            cf_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200, json={"success": True, "result": {"queued": ["ola@fjord.no"]}}
            )

        monkeypatch.setattr(
            mail,
            "_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(_cf_handler)),
        )
        cf_settings = Settings(
            cloudflare_account_id="acct-123",
            cloudflare_email_token=SecretStr("secret-token"),
            mail_from="no-reply@myntos.no",
            mail_from_name="Myntos \x9b \ud800",
            mail_guard_enabled=False,
        )
        delivery = await mail.CloudflareMailer(cf_settings).send(
            mail.Mail(
                to="ola@fjord.no",
                subject="Invitasjon \x9b \ud800",
                text="Hei \ud800 verden",
                html="<p>Hei \ud800 verden</p>",
                attachments=(mail.MailAttachment(filename="vedlegg_\ud800.pdf", data=b"%PDF"),),
            )
        )
        assert delivery.sent is True
        assert len(cf_payloads) == 1
        assert "\ud800" not in cf_payloads[0]["mime_message"]
        assert "\x9b" not in cf_payloads[0]["mime_message"]

        # 2. doc_mail HTTP relay + MIME builder serialize cleanly with surrogates.
        http_payloads: list[dict[str, Any]] = []

        def _doc_http_handler(request: httpx.Request) -> httpx.Response:
            http_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(202, json={"ok": True})

        monkeypatch.setattr(
            doc_mail,
            "_http_client",
            lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(_doc_http_handler)),
        )
        http_cfg = doc_mail.EeaDocMailSettings(
            eea_doc_mail_http_url="https://relay.example.eu/send",
            eea_doc_mail_http_api_key=SecretStr("relay-key"),
            eea_doc_mail_http_from="faktura@myntos.no",
        )
        doc_res = await doc_mail.send_document_email(
            db,
            company_id=1,
            document_kind=DocumentEmailKind.FAKTURA,
            document_ref_id=77,
            recipient_email="ola@fjord.no",
            sender_name="Blåbær \x9b \ud800 AS",
            subject="Faktura \x9b \ud800 1001",
            text_body="Tekst med \ud800 surrogat",
            html_body="<p>HTML med \ud800 surrogat</p>",
            attachments=(
                doc_mail.DocumentAttachment(filename="faktura_\ud800.pdf", data=b"%PDF-1.4"),
            ),
            settings=http_cfg,
        )
        assert doc_res.sent is True
        assert "\ud800" not in http_payloads[0]["text"]
        assert "\ud800" not in http_payloads[0]["html"]
        assert "\ud800" not in http_payloads[0]["mime_message"]
        assert "\x9b" not in http_payloads[0]["subject"]

        # 3. Built MIME bytes encode cleanly under strict SMTP policy too.
        mime = doc_mail.build_document_mime_message(
            sender_email="faktura@myntos.no",
            sender_name="Blåbær \ud800 AS",
            recipient_email="ola@fjord.no",
            subject="Faktura \ud800",
            text_body="Hei \ud800",
            html_body="<p>Hei \ud800</p>",
        )
        assert len(mime.as_bytes(policy=SMTP_EMAIL_POLICY)) > 0

        # 4. Reminder email survives surrogates without crashing the sweep.
        rem_res = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="ola@fjord.no",
            subject="Frist \x9b \ud800 i morgen",
            text_body="MVA-frist \ud800",
            html_body="<p>MVA-frist \ud800</p>",
            settings=http_cfg,
            app_settings=Settings(mail_guard_enabled=False),
        )
        assert rem_res.sent is True

        # 5. Subject consisting solely of C1 controls / surrogates is rejected cleanly as empty.
        with pytest.raises(InvalidPortalRequestError, match="emnefeltet kan ikke være tomt"):
            await doc_mail.send_document_email(
                db,
                company_id=1,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=78,
                recipient_email="ola@fjord.no",
                subject="\x9b\ud800",
                text_body="Hei",
                settings=http_cfg,
            )
        empty_rem = await doc_mail_reminders.send_eea_reminder_email(
            recipient_email="ola@fjord.no",
            subject="\x9b\ud800",
            text_body="Hei",
            settings=http_cfg,
            app_settings=Settings(mail_guard_enabled=False),
        )
        assert empty_rem.sent is False
        assert empty_rem.error == "invalid_recipient_or_subject"
    finally:
        mail_guard.reset_mail_guard()


# --- 3. doc_mail.py: suppressed BCC skipped without blocking customer invoice -


async def test_doc_mail_skips_suppressed_bcc_and_still_delivers_to_customer(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mail_guard.reset_mail_guard()
    db = cast(AsyncSession, _FakeAsyncSession())
    dead_bcc_unicode = "arkiv@blåbær.no"
    dead_bcc_punycode = "arkiv@xn--blbr-roah.no"

    try:
        # Record a 550 bounce on the Punycode spelling (as returned by SMTP relays).
        mail_guard.record_recipient_bounce(dead_bcc_punycode)

        # 1. SMTP delivery omits the suppressed BCC (matched across IDN spellings)
        # while still delivering the invoice to the customer.
        sent_messages: list[EmailMessage] = []

        def _fake_smtp(message: EmailMessage, _cfg: doc_mail.EeaDocMailSettings) -> None:
            sent_messages.append(message)

        monkeypatch.setattr(doc_mail, "_deliver_smtp", _fake_smtp)
        monkeypatch.setattr(
            doc_mail,
            "get_settings",
            lambda: Settings(mail_guard_enabled=True),
        )
        smtp_cfg = doc_mail.EeaDocMailSettings(
            eea_doc_mail_smtp_host="127.0.0.1",
            eea_doc_mail_smtp_port=2525,
            eea_doc_mail_smtp_from="faktura@myntos.no",
            eea_doc_mail_smtp_use_tls=False,
        )

        with caplog.at_level(logging.INFO, logger="myntos.core.doc_mail"):
            smtp_res = await doc_mail.send_document_email(
                db,
                company_id=7,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=101,
                recipient_email="kunde@fjord-regnskap.no",
                bcc_email=dead_bcc_unicode,
                subject="Faktura 101",
                text_body="Vedlagt faktura.",
                settings=smtp_cfg,
            )

        assert smtp_res.sent is True
        assert smtp_res.log.status == DocumentEmailStatus.SENDT
        assert "blindkopi (BCC) ble hoppet over" in (smtp_res.error or "")
        assert len(sent_messages) == 1
        assert sent_messages[0]["Bcc"] is None
        assert str(sent_messages[0]["To"]) == "kunde@fjord-regnskap.no"

        doc_records = [r for r in caplog.records if r.name == "myntos.core.doc_mail"]
        assert any(
            "BCC suppressed" in r.getMessage() for r in doc_records if r.levelno == logging.WARNING
        )
        assert any(
            "has_bcc=False" in r.getMessage() for r in doc_records if r.levelno == logging.INFO
        )
        for rec in doc_records:
            assert dead_bcc_unicode not in rec.getMessage()
            assert dead_bcc_punycode not in rec.getMessage()

        # 2. HTTP relay also omits the suppressed BCC from JSON payload and MIME.
        http_payloads: list[dict[str, Any]] = []

        def _http_handler(request: httpx.Request) -> httpx.Response:
            http_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(202, json={"ok": True})

        monkeypatch.setattr(
            doc_mail,
            "_http_client",
            lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(_http_handler)),
        )
        http_cfg = doc_mail.EeaDocMailSettings(
            eea_doc_mail_http_url="https://relay.example.eu/send",
            eea_doc_mail_http_api_key=SecretStr("relay-key"),
            eea_doc_mail_http_from="faktura@myntos.no",
        )
        http_res = await doc_mail.send_document_email(
            db,
            company_id=7,
            document_kind=DocumentEmailKind.FAKTURA,
            document_ref_id=102,
            recipient_email="kunde@fjord-regnskap.no",
            bcc_email=dead_bcc_unicode,
            subject="Faktura 102",
            text_body="Vedlagt faktura.",
            settings=http_cfg,
        )
        assert http_res.sent is True
        assert "bcc" not in http_payloads[0]
        assert "blindkopi (BCC) ble hoppet over" in (http_res.error or "")

        # 3. When mail_guard_enabled=False, BCC suppression is honored as disabled.
        monkeypatch.setattr(
            doc_mail,
            "get_settings",
            lambda: Settings(mail_guard_enabled=False),
        )
        sent_messages.clear()
        unguarded_res = await doc_mail.send_document_email(
            db,
            company_id=7,
            document_kind=DocumentEmailKind.FAKTURA,
            document_ref_id=103,
            recipient_email="kunde@fjord-regnskap.no",
            bcc_email=dead_bcc_unicode,
            subject="Faktura 103",
            text_body="Vedlagt faktura.",
            settings=smtp_cfg,
        )
        assert unguarded_res.sent is True
        assert unguarded_res.error is None
        assert str(sent_messages[0]["Bcc"]) == dead_bcc_punycode

        # 4. When primary recipient is suppressed, no delivery runs and no spurious
        # BCC-suppressed warning is logged.
        monkeypatch.setattr(
            doc_mail,
            "get_settings",
            lambda: Settings(mail_guard_enabled=True),
        )
        mail_guard.record_recipient_bounce("kunde@fjord-regnskap.no")
        caplog.clear()
        sent_messages.clear()
        with caplog.at_level(logging.WARNING, logger="myntos.core.doc_mail"):
            blocked_res = await doc_mail.send_document_email(
                db,
                company_id=7,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=104,
                recipient_email="kunde@fjord-regnskap.no",
                bcc_email=dead_bcc_unicode,
                subject="Faktura 104",
                text_body="Vedlagt faktura.",
                settings=smtp_cfg,
            )
        assert blocked_res.sent is False
        assert blocked_res.log.status == DocumentEmailStatus.FEILET
        assert len(sent_messages) == 0
        warn_texts = [r.getMessage() for r in caplog.records if r.name == "myntos.core.doc_mail"]
        assert not any("BCC suppressed" in msg for msg in warn_texts)
    finally:
        mail_guard.reset_mail_guard()
