"""Dedicated EEA outbound document email client (docs/FEATURES.md #69).

Accounting documents (invoices, quotes, reminders, payslips, and deadline
notices) contain personal data and statutory bookkeeping records that must stay
inside the EEA. Myntos therefore **never** routes document mail through
Cloudflare Email Sending (:mod:`myntos.core.mail`), which carries no EEA-only
processing guarantee and is reserved strictly for account lifecycle messages.

Two EEA-capable transports are supported, configured via dedicated ``EEA_DOC_MAIL_*``
environment variables:

1. **SMTP over TLS/STARTTLS** (preferred when both are configured):
   ``EEA_DOC_MAIL_SMTP_HOST``, ``EEA_DOC_MAIL_SMTP_PORT`` (default ``587``),
   ``EEA_DOC_MAIL_SMTP_USERNAME``, ``EEA_DOC_MAIL_SMTP_PASSWORD``,
   ``EEA_DOC_MAIL_SMTP_FROM`` (or ``EEA_DOC_MAIL_FROM``), and
   ``EEA_DOC_MAIL_SMTP_USE_TLS`` (default ``true``; port ``465`` uses implicit
   TLS via ``SMTP_SSL`` and other ports negotiate ``STARTTLS`` with system CA
   verification).
2. **EEA HTTP mail relay**:
   ``EEA_DOC_MAIL_HTTP_URL``, ``EEA_DOC_MAIL_HTTP_API_KEY`` (or
   ``EEA_DOC_MAIL_API_KEY``), and ``EEA_DOC_MAIL_HTTP_FROM`` (or
   ``EEA_DOC_MAIL_SMTP_FROM`` / ``EEA_DOC_MAIL_FROM``).

When neither transport is configured, :func:`send_document_email` fails closed
with :class:`DocumentMailNotConfiguredError` (HTTP 503) explaining how to
configure an EEA mail provider in ``.env``. Every actual delivery attempt writes
an audit row in :class:`~myntos.domain.faktura.portal_models.DocumentEmailLog`.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import smtplib
import ssl
from collections.abc import Sequence
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Literal

import httpx
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.core.mail_guard import non_deliverable_reason
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.identity.errors import EmailDeliveryUnavailableError

logger = logging.getLogger(__name__)

_DEFAULT_NOT_CONFIGURED_MESSAGE = (
    "EØS-godkjent dokument-e-post er ikke konfigurert på denne installasjonen. "
    "Myntos sender aldri fakturaer, tilbud, purringer eller lønnsslipper via "
    "Cloudflare-kontoepost av hensyn til GDPR og EØS-krav. "
    "Konfigurer en EØS-leverandør i .env med EEA_DOC_MAIL_SMTP_HOST og "
    "EEA_DOC_MAIL_SMTP_FROM (eventuelt port, brukernavn og passord), eller "
    "EEA_DOC_MAIL_HTTP_URL, EEA_DOC_MAIL_HTTP_API_KEY og EEA_DOC_MAIL_SMTP_FROM."
)


class DocumentMailNotConfiguredError(EmailDeliveryUnavailableError):
    """No EEA outbound document mail provider is configured (HTTP 503)."""

    def __init__(self, message: str = _DEFAULT_NOT_CONFIGURED_MESSAGE) -> None:
        super().__init__(message)


class EeaDocMailSettings(BaseSettings):
    """Runtime settings for the EEA outbound document email client.

    Reads only ``EEA_DOC_MAIL_*`` variables and deliberately never inspects
    ``SMTP_*``, ``CLOUDFLARE_*``, or ``MAIL_FROM`` so account mail cannot
    silently leak into document delivery.
    """

    model_config = SettingsConfigDict(
        env_file=None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    eea_doc_mail_smtp_host: str | None = None
    eea_doc_mail_smtp_port: int = 587
    eea_doc_mail_smtp_username: str | None = None
    eea_doc_mail_smtp_password: SecretStr | None = None
    eea_doc_mail_smtp_from: str | None = None
    eea_doc_mail_smtp_from_name: str = "Myntos"
    eea_doc_mail_smtp_use_tls: bool = True
    eea_doc_mail_smtp_timeout_seconds: float = 15.0

    eea_doc_mail_http_url: str | None = None
    eea_doc_mail_http_api_key: SecretStr | None = None
    eea_doc_mail_api_key: SecretStr | None = None
    eea_doc_mail_http_from: str | None = None
    eea_doc_mail_from: str | None = None
    eea_doc_mail_http_timeout_seconds: float = 15.0

    @field_validator(
        "eea_doc_mail_smtp_host",
        "eea_doc_mail_smtp_username",
        "eea_doc_mail_smtp_from",
        "eea_doc_mail_http_url",
        "eea_doc_mail_http_from",
        "eea_doc_mail_from",
        mode="before",
    )
    @classmethod
    def _blank_str_is_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @field_validator(
        "eea_doc_mail_smtp_password",
        "eea_doc_mail_http_api_key",
        "eea_doc_mail_api_key",
        mode="before",
    )
    @classmethod
    def _blank_secret_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def effective_smtp_from(self) -> str | None:
        return self.eea_doc_mail_smtp_from or self.eea_doc_mail_from

    @property
    def effective_http_from(self) -> str | None:
        return self.eea_doc_mail_http_from or self.eea_doc_mail_smtp_from or self.eea_doc_mail_from

    @property
    def effective_http_api_key(self) -> str | None:
        secret = self.eea_doc_mail_http_api_key or self.eea_doc_mail_api_key
        if secret is None:
            return None
        val = secret.get_secret_value().strip()
        return val or None

    @property
    def smtp_configured(self) -> bool:
        return bool(self.eea_doc_mail_smtp_host and self.effective_smtp_from)

    @property
    def http_configured(self) -> bool:
        return bool(
            self.eea_doc_mail_http_url and self.effective_http_api_key and self.effective_http_from
        )


def get_eea_doc_mail_settings() -> EeaDocMailSettings:
    """Load EEA document mail settings, honoring the same ``env_file`` policy as core Settings."""
    env_file = Settings.model_config.get("env_file")
    return EeaDocMailSettings(_env_file=env_file)


def is_eea_doc_mail_configured(settings: EeaDocMailSettings | None = None) -> bool:
    """Whether an EEA-compliant SMTP or HTTP document mail transport is configured."""
    resolved = settings if settings is not None else get_eea_doc_mail_settings()
    return resolved.smtp_configured or resolved.http_configured


def eea_doc_mail_provider(
    settings: EeaDocMailSettings | None = None,
) -> Literal["smtp", "http", "none"]:
    """Which EEA document transport is active (SMTP takes precedence over HTTP)."""
    resolved = settings if settings is not None else get_eea_doc_mail_settings()
    if resolved.smtp_configured:
        return "smtp"
    if resolved.http_configured:
        return "http"
    return "none"


@dataclass(frozen=True, slots=True)
class DocumentAttachment:
    """A binary file attached to an outbound business document email."""

    filename: str
    data: bytes
    content_type: str = "application/pdf"


@dataclass(frozen=True, slots=True)
class DocumentMailResult:
    """Result of one EEA outbound document email attempt, paired with its audit log row."""

    log: DocumentEmailLog
    sent: bool
    provider: Literal["smtp", "http"]
    error: str | None = None


def _header_safe(value: str) -> str:
    """Strip CR/LF characters so user input can never inject MIME headers."""
    return value.replace("\r", " ").replace("\n", " ").strip()


_FORBIDDEN_EMAIL_CHARS = frozenset(",;<>\"'\\()[] \t\r\n")


def _validate_email_address(address: str, *, field_label: str = "mottakeradressen") -> str:
    # Reject control characters before stripping so CRLF/NUL cannot silently
    # reshape a recipient header into multiple recipients or extra MIME headers.
    raw = address.strip()
    if not raw or len(raw) > 255 or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise InvalidPortalRequestError(f"{field_label} er ikke en gyldig e-postadresse")
    if any(ch in _FORBIDDEN_EMAIL_CHARS for ch in raw) or raw.count("@") != 1:
        raise InvalidPortalRequestError(f"{field_label} er ikke en gyldig e-postadresse")
    local, _, domain = raw.partition("@")
    if (
        not local
        or not domain
        or "." not in domain
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or domain.startswith(".")
        or domain.endswith(".")
        or ".." in domain
    ):
        raise InvalidPortalRequestError(f"{field_label} er ikke en gyldig e-postadresse")
    return raw


def build_document_mime_message(
    *,
    sender_email: str,
    sender_name: str,
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    reply_to: str | None = None,
    attachments: Sequence[DocumentAttachment] = (),
) -> EmailMessage:
    """Compose an RFC 5322 MIME message with optional HTML alternative and attachments."""
    clean_sender = _validate_email_address(sender_email, field_label="avsenderadressen")
    clean_recipient = _validate_email_address(recipient_email)

    local, _, domain = clean_sender.partition("@")
    message = EmailMessage()
    message["From"] = Address(_header_safe(sender_name) or "Myntos", local, domain)
    message["To"] = Address(addr_spec=clean_recipient)
    message["Subject"] = _header_safe(subject)[:255]
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=domain)
    if reply_to:
        message["Reply-To"] = Address(
            addr_spec=_validate_email_address(reply_to, field_label="svaradressen")
        )

    message.set_content(text_body)
    if html_body:
        message.add_alternative(html_body, subtype="html")

    for attachment in attachments:
        maintype, sep, subtype = attachment.content_type.partition("/")
        if not sep or not maintype or not subtype:
            maintype, subtype = "application", "octet-stream"
        message.add_attachment(
            attachment.data,
            maintype=maintype.strip().lower(),
            subtype=subtype.strip().lower(),
            filename=_header_safe(attachment.filename) or "dokument.pdf",
        )
    return message


def _deliver_smtp(message: EmailMessage, settings: EeaDocMailSettings) -> None:
    """Synchronous SMTP delivery, executed inside a worker thread via ``asyncio.to_thread``."""
    host = settings.eea_doc_mail_smtp_host
    if not host:  # pragma: no cover - guarded by smtp_configured
        raise DocumentMailNotConfiguredError
    to_header = str(message.get("To") or "")
    problem = non_deliverable_reason(to_header)
    if problem is not None:
        raise RuntimeError(problem)

    port = settings.eea_doc_mail_smtp_port
    timeout = settings.eea_doc_mail_smtp_timeout_seconds
    use_tls = settings.eea_doc_mail_smtp_use_tls

    client: smtplib.SMTP | smtplib.SMTP_SSL
    if use_tls and port == 465:
        client = smtplib.SMTP_SSL(
            host,
            port,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    else:
        client = smtplib.SMTP(host, port, timeout=timeout)

    with client:
        if use_tls and port != 465:
            client.starttls(context=ssl.create_default_context())
        if (
            settings.eea_doc_mail_smtp_username is not None
            and settings.eea_doc_mail_smtp_password is not None
        ):
            client.login(
                settings.eea_doc_mail_smtp_username,
                settings.eea_doc_mail_smtp_password.get_secret_value(),
            )
        client.send_message(message)


def _http_client(timeout_seconds: float) -> httpx.AsyncClient:
    """Seam for unit tests to substitute an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=5.0))


async def _deliver_http(
    *,
    message: EmailMessage,
    sender_email: str,
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str | None,
    attachments: Sequence[DocumentAttachment],
    settings: EeaDocMailSettings,
) -> None:
    """Deliver a document email through a configured EEA HTTPS mail relay."""
    url = settings.eea_doc_mail_http_url
    api_key = settings.effective_http_api_key
    if not url or not api_key:  # pragma: no cover - guarded by http_configured
        raise DocumentMailNotConfiguredError
    problem = non_deliverable_reason(recipient_email)
    if problem is not None:
        raise RuntimeError(problem)

    payload: dict[str, object] = {
        "from": sender_email,
        "to": [recipient_email],
        "subject": subject,
        "text": text_body,
        "mime_message": message.as_string(),
        "attachments": [
            {
                "filename": _header_safe(att.filename) or "dokument.pdf",
                "content_type": att.content_type,
                "content_base64": base64.b64encode(att.data).decode("ascii"),
            }
            for att in attachments
        ],
    }
    if html_body:
        payload["html"] = html_body

    async with _http_client(settings.eea_doc_mail_http_timeout_seconds) as client:
        response = await client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}")


async def send_document_email(
    db: AsyncSession,
    *,
    company_id: int,
    document_kind: DocumentEmailKind | str,
    document_ref_id: int,
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    attachments: Sequence[DocumentAttachment] = (),
    reply_to: str | None = None,
    sender_name: str | None = None,
    sent_by_user_id: int | None = None,
    settings: EeaDocMailSettings | None = None,
) -> DocumentMailResult:
    """Send an accounting document via the dedicated EEA mail transport and log it.

    Raises :class:`DocumentMailNotConfiguredError` (HTTP 503) immediately when
    no EEA mail provider is configured, and never silently falls back to Cloudflare.
    Transport failures (SMTP timeout, refused relay, HTTP 4xx/5xx) are recorded
    as ``status = feilet`` in :class:`DocumentEmailLog` and returned cleanly so
    the audit trail is preserved.
    """
    resolved = settings if settings is not None else get_eea_doc_mail_settings()
    provider = eea_doc_mail_provider(resolved)
    if provider == "none":
        raise DocumentMailNotConfiguredError

    kind = (
        document_kind
        if isinstance(document_kind, DocumentEmailKind)
        else DocumentEmailKind(document_kind)
    )
    clean_recipient = _validate_email_address(recipient_email)
    clean_subject = _header_safe(subject)[:255]
    if not clean_subject:
        raise InvalidPortalRequestError("emnefeltet kan ikke være tomt")

    sender_email = (
        resolved.effective_smtp_from if provider == "smtp" else resolved.effective_http_from
    )
    if not sender_email:  # pragma: no cover - guarded by provider != "none"
        raise DocumentMailNotConfiguredError

    message = build_document_mime_message(
        sender_email=sender_email,
        sender_name=sender_name or resolved.eea_doc_mail_smtp_from_name,
        recipient_email=clean_recipient,
        subject=clean_subject,
        text_body=text_body,
        html_body=html_body,
        reply_to=reply_to,
        attachments=attachments,
    )

    error_text: str | None = None
    sent = False
    try:
        if provider == "smtp":
            await asyncio.to_thread(_deliver_smtp, message, resolved)
        else:
            await _deliver_http(
                message=message,
                sender_email=sender_email,
                recipient_email=clean_recipient,
                subject=clean_subject,
                text_body=text_body,
                html_body=html_body,
                attachments=attachments,
                settings=resolved,
            )
        sent = True
        logger.info(
            "EEA document email sent via %s: company_id=%s kind=%s ref=%s message_id=%s",
            provider,
            company_id,
            kind.value,
            document_ref_id,
            message["Message-ID"],
        )
    except (OSError, smtplib.SMTPException, httpx.HTTPError, RuntimeError) as exc:
        error_text = str(exc)[:500]
        # Never pass exc_info for SMTPRecipientsRefused: its repr embeds the
        # recipient email address verbatim into logs and /drift/.
        if isinstance(exc, smtplib.SMTPRecipientsRefused):
            logger.error(
                "EEA document email failed via %s: company_id=%s kind=%s ref=%s (%s)",
                provider,
                company_id,
                kind.value,
                document_ref_id,
                type(exc).__name__,
            )
        else:
            logger.error(
                "EEA document email failed via %s: company_id=%s kind=%s ref=%s",
                provider,
                company_id,
                kind.value,
                document_ref_id,
                exc_info=exc,
            )

    log_row = DocumentEmailLog(
        company_id=company_id,
        document_kind=kind,
        document_ref_id=document_ref_id,
        recipient_email=clean_recipient,
        subject=clean_subject,
        status=DocumentEmailStatus.SENDT if sent else DocumentEmailStatus.FEILET,
        error_message=error_text,
        sent_by_user_id=sent_by_user_id,
        sent_at=utc_now(),
    )
    db.add(log_row)
    await db.flush()
    return DocumentMailResult(log=log_row, sent=sent, provider=provider, error=error_text)
