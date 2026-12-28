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
import copy
import logging
import smtplib
import ssl
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import default as default_email_policy
from email.utils import formatdate, getaddresses, make_msgid
from typing import Literal
from urllib.parse import urlparse

import httpx
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.core.clock import utc_now
from myntos.core.config import Settings, active_env_files
from myntos.core.mail import _header_safe as _header_safe
from myntos.core.mail import _validate_address
from myntos.core.mail_guard import (
    is_recipient_suppressed,
    non_deliverable_reason,
    record_recipient_bounce,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.identity.errors import EmailDeliveryUnavailableError

logger = logging.getLogger(__name__)


def _default_not_configured_message() -> str:
    return (
        "E-postutsending av dokumenter er midlertidig utilgjengelig. "
        "Prøv igjen senere, eller bruk kundelenke eller last ned PDF i stedet."
    )


class DocumentMailNotConfiguredError(EmailDeliveryUnavailableError):
    """No EEA outbound document mail provider is configured (HTTP 503)."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(_default_not_configured_message() if message is None else message)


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
    eea_doc_mail_smtp_from_name: str = Field(default_factory=brand_name)
    eea_doc_mail_smtp_use_tls: bool = True
    eea_doc_mail_smtp_timeout_seconds: float = 20.0

    eea_doc_mail_http_url: str | None = None
    eea_doc_mail_http_api_key: SecretStr | None = None
    eea_doc_mail_api_key: SecretStr | None = None
    eea_doc_mail_http_from: str | None = None
    eea_doc_mail_from: str | None = None
    eea_doc_mail_http_timeout_seconds: float = 20.0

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

    @field_validator("eea_doc_mail_smtp_from_name", mode="before")
    @classmethod
    def _blank_from_name_uses_brand(cls, value: object) -> object:
        if value is None:
            return brand_name()
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or brand_name()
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
    if Settings.model_config.get("env_file") is None:
        return EeaDocMailSettings(_env_file=None)
    return EeaDocMailSettings(_env_file=active_env_files())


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
class InlineImage:
    """An inline CID image embedded inside an HTML email via ``multipart/related``."""

    content_id: str
    filename: str
    data: bytes
    content_type: str = "image/jpeg"


@dataclass(frozen=True, slots=True)
class DocumentMailResult:
    """Result of one EEA outbound document email attempt, paired with its audit log row."""

    log: DocumentEmailLog
    sent: bool
    provider: Literal["smtp", "http"]
    error: str | None = None
    partial_refusals: int = 0


class _SmtpStageError(RuntimeError):
    """Wrap an SMTP failure with the zero-PII protocol stage where it failed."""

    def __init__(self, stage: str, cause: Exception) -> None:
        self.stage = stage
        self.cause = cause
        super().__init__(str(cause))


class _HttpRelayStatusError(RuntimeError):
    """Non-2xx response from a configured EEA HTTP mail relay."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}")


def log_eea_doc_mail_startup_status(settings: EeaDocMailSettings | None = None) -> None:
    """Emit a single zero-PII startup log line describing EEA document mail readiness."""
    resolved = settings if settings is not None else get_eea_doc_mail_settings()
    provider = eea_doc_mail_provider(resolved)
    if provider == "smtp":
        has_user = resolved.eea_doc_mail_smtp_username is not None
        has_pass = resolved.eea_doc_mail_smtp_password is not None
        logger.info(
            "EEA document mail transport ready: provider=smtp host=%s port=%s tls=%s auth=%s",
            resolved.eea_doc_mail_smtp_host,
            resolved.eea_doc_mail_smtp_port,
            resolved.eea_doc_mail_smtp_use_tls,
            has_user and has_pass,
        )
        if has_user != has_pass:
            logger.warning(
                "EEA SMTP credentials incomplete (username_set=%s password_set=%s); "
                "SMTP AUTH will be skipped until both are configured",
                has_user,
                has_pass,
            )
    elif provider == "http":
        parsed = urlparse(resolved.eea_doc_mail_http_url or "")
        logger.info(
            "EEA document mail transport ready: provider=http host=%s",
            parsed.hostname or "unknown",
        )
    else:
        logger.info("EEA document mail transport not configured (provider=none)")


def _validate_email_address(address: str, *, field_label: str = "mottakeradressen") -> str:
    try:
        return _validate_address(address, role=field_label)
    except ValueError as err:
        from myntos.domain.faktura.portal_errors import InvalidPortalRequestError

        raise InvalidPortalRequestError(f"{field_label} er ikke en gyldig e-postadresse") from err


def build_document_mime_message(
    *,
    sender_email: str,
    sender_name: str,
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    reply_to: str | None = None,
    bcc_email: str | None = None,
    attachments: Sequence[DocumentAttachment] = (),
    inline_images: Sequence[InlineImage] = (),
    max_line_length: int | None = None,
) -> EmailMessage:
    """Compose an RFC 5322 MIME message with optional HTML alternative and attachments.

    When ``bcc_email`` is supplied (and differs from ``recipient_email``), it is
    stored on the message's ``Bcc`` header so :meth:`smtplib.SMTP.send_message`
    delivers an envelope copy while stripping the ``Bcc`` header before sending.
    """
    clean_sender = _validate_email_address(sender_email, field_label="avsenderadressen")
    clean_recipient = _validate_email_address(recipient_email)
    clean_bcc: str | None = None
    if bcc_email and bcc_email.strip():
        candidate = _validate_email_address(bcc_email, field_label="blindkopi-adressen")
        if candidate.lower() != clean_recipient.lower():
            clean_bcc = candidate

    local, _, domain = clean_sender.partition("@")
    message = (
        EmailMessage(policy=default_email_policy.clone(max_line_length=max_line_length))
        if max_line_length is not None
        else EmailMessage()
    )
    message["From"] = Address(_header_safe(sender_name) or brand_name(), local, domain)
    message["To"] = Address(addr_spec=clean_recipient)
    if clean_bcc is not None:
        message["Bcc"] = Address(addr_spec=clean_bcc)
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
        if inline_images:
            payload_parts = message.get_payload()
            if isinstance(payload_parts, list) and payload_parts:
                html_part = payload_parts[-1]
                if isinstance(html_part, EmailMessage):
                    for image in inline_images:
                        maintype, sep, subtype = image.content_type.partition("/")
                        if not sep or not maintype or not subtype:
                            maintype, subtype = "image", "jpeg"
                        clean_cid = _header_safe(image.content_id).strip("<>")
                        if not clean_cid:
                            continue
                        html_part.add_related(
                            image.data,
                            maintype=maintype.strip().lower(),
                            subtype=subtype.strip().lower(),
                            cid=f"<{clean_cid}>",
                            filename=_header_safe(image.filename) or "firmalogo.jpg",
                        )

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


def _extract_header_addresses(message: EmailMessage, header_name: str) -> list[str]:
    """Return bare email addresses from all instances of ``header_name``."""
    raw_values = [str(val) for val in message.get_all(header_name, [])]
    return [addr.strip() for _, addr in getaddresses(raw_values) if addr.strip()]


_PRE_DATA_RETRY_STAGES = frozenset(
    {"connect", "ehlo", "starttls", "ehlo_tls", "auth", "mail_from", "rcpt_to"}
)
_TRANSIENT_SMTP_RETRY_ERRORS = (
    TimeoutError,
    ConnectionError,
    smtplib.SMTPServerDisconnected,
    smtplib.SMTPConnectError,
)


def _track_send_stages(client: object, stage_ref: list[str]) -> None:
    """Instrument real smtplib ``mail``/``rcpt``/``data`` so logs report the exact stage."""
    for method_name, stage_name in (("mail", "mail_from"), ("rcpt", "rcpt_to"), ("data", "data")):
        orig = getattr(client, method_name, None)
        if not callable(orig):
            continue

        def _make_wrapper(fn: Callable[..., object], target_stage: str) -> Callable[..., object]:
            def _wrapped(*args: object, **kwargs: object) -> object:
                stage_ref[0] = target_stage
                return fn(*args, **kwargs)

            return _wrapped

        setattr(client, method_name, _make_wrapper(orig, stage_name))


def _deliver_smtp_once(
    message: EmailMessage, settings: EeaDocMailSettings
) -> dict[str, tuple[int, bytes]] | None:
    host = settings.eea_doc_mail_smtp_host
    if not host:  # pragma: no cover - guarded by smtp_configured
        raise DocumentMailNotConfiguredError

    port = settings.eea_doc_mail_smtp_port
    timeout = settings.eea_doc_mail_smtp_timeout_seconds
    use_tls = settings.eea_doc_mail_smtp_use_tls
    stage_ref = ["connect"]
    implicit_tls = use_tls and port in (465, 2465)
    try:
        client: smtplib.SMTP | smtplib.SMTP_SSL
        if implicit_tls:
            client = smtplib.SMTP_SSL(
                host,
                port,
                timeout=timeout,
                context=ssl.create_default_context(),
            )
        else:
            client = smtplib.SMTP(host, port, timeout=timeout)

        with client:
            if use_tls and not implicit_tls:
                stage_ref[0] = "ehlo"
                client.ehlo()
                stage_ref[0] = "starttls"
                client.starttls(context=ssl.create_default_context())
                stage_ref[0] = "ehlo_tls"
                client.ehlo()
            if (
                settings.eea_doc_mail_smtp_username is not None
                and settings.eea_doc_mail_smtp_password is not None
            ):
                stage_ref[0] = "auth"
                client.login(
                    settings.eea_doc_mail_smtp_username,
                    settings.eea_doc_mail_smtp_password.get_secret_value(),
                )
            stage_ref[0] = "send_message"
            _track_send_stages(client, stage_ref)
            refused = client.send_message(message)
            return refused or None
    except (OSError, smtplib.SMTPException) as exc:
        raise _SmtpStageError(stage_ref[0], exc) from exc


def _deliver_smtp(
    message: EmailMessage, settings: EeaDocMailSettings
) -> dict[str, tuple[int, bytes]] | None:
    """Synchronous SMTP delivery, executed inside a worker thread via ``asyncio.to_thread``.

    Retries **once** on a fresh SMTP connection only when a transient network
    timeout or disconnect happens strictly before ``DATA`` is transmitted
    (``connect``, ``ehlo``, ``starttls``, ``auth``, ``mail_from``, or
    ``rcpt_to``), so temporary relay worker stalls self-heal without any risk
    of duplicate invoice emails.

    Returns any partially refused recipients dict returned by
    :meth:`smtplib.SMTP.send_message` (empty or ``None`` when every recipient
    was accepted).
    """
    host = settings.eea_doc_mail_smtp_host
    if not host:  # pragma: no cover - guarded by smtp_configured
        raise DocumentMailNotConfiguredError

    to_addresses = _extract_header_addresses(message, "To")
    if not to_addresses:
        raise RuntimeError("invalid recipient domain")
    for addr in to_addresses:
        problem = non_deliverable_reason(addr)
        if problem is not None:
            raise RuntimeError(problem)
    for addr in _extract_header_addresses(message, "Bcc"):
        bcc_problem = non_deliverable_reason(addr)
        if bcc_problem is not None:
            raise RuntimeError(bcc_problem)

    has_user = settings.eea_doc_mail_smtp_username is not None
    has_pass = settings.eea_doc_mail_smtp_password is not None
    if has_user != has_pass:
        logger.warning(
            "EEA SMTP credentials incomplete (username_set=%s password_set=%s); skipping SMTP AUTH",
            has_user,
            has_pass,
        )

    for attempt in (1, 2):
        try:
            return _deliver_smtp_once(message, settings)
        except _SmtpStageError as err:
            can_retry = (
                attempt == 1
                and err.stage in _PRE_DATA_RETRY_STAGES
                and isinstance(err.cause, _TRANSIENT_SMTP_RETRY_ERRORS)
            )
            if not can_retry:
                raise
            logger.warning(
                "EEA SMTP transient failure at stage=%s (%s); retrying once on fresh connection",
                err.stage,
                type(err.cause).__name__,
            )
    return None  # pragma: no cover - loop always returns or raises on attempt 2


def _http_client(timeout_seconds: float) -> httpx.AsyncClient:
    """Seam for unit tests to substitute an ``httpx.MockTransport``."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_seconds, connect=5.0),
        trust_env=False,
        follow_redirects=False,
    )


async def _deliver_http(
    *,
    message: EmailMessage,
    sender_email: str,
    recipient_email: str,
    reply_to: str | None = None,
    bcc_email: str | None = None,
    subject: str,
    text_body: str,
    html_body: str | None,
    attachments: Sequence[DocumentAttachment],
    inline_images: Sequence[InlineImage] = (),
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
    if bcc_email:
        bcc_problem = non_deliverable_reason(bcc_email)
        if bcc_problem is not None:
            raise RuntimeError(bcc_problem)

    # Never embed Bcc inside the transmitted MIME text sent to HTTP relays;
    # deepcopy so the caller's message headers list is never mutated in place.
    wire_message = copy.deepcopy(message)
    del wire_message["Bcc"]

    payload: dict[str, object] = {
        "from": sender_email,
        "to": [recipient_email],
        "subject": subject,
        "text": text_body,
        "mime_message": wire_message.as_string(),
        "attachments": [
            {
                "filename": _header_safe(att.filename) or "dokument.pdf",
                "content_type": att.content_type,
                "content_base64": base64.b64encode(att.data).decode("ascii"),
            }
            for att in attachments
        ],
    }
    if reply_to:
        payload["reply_to"] = reply_to
    if bcc_email:
        payload["bcc"] = [bcc_email]
    if html_body:
        payload["html"] = html_body
    if inline_images:
        payload["inline_images"] = [
            {
                "content_id": _header_safe(img.content_id).strip("<>"),
                "filename": _header_safe(img.filename) or "firmalogo.jpg",
                "content_type": img.content_type,
                "content_base64": base64.b64encode(img.data).decode("ascii"),
            }
            for img in inline_images
        ]

    async with _http_client(settings.eea_doc_mail_http_timeout_seconds) as client:
        response = await client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
    if response.status_code >= 400:
        raise _HttpRelayStatusError(response.status_code)


def _classify_delivery_failure(
    exc: Exception, *, provider: Literal["smtp", "http"]
) -> tuple[str, str, int | None, bool, str]:
    """Return ``(category, stage, status_code, include_exc_info, log_error_summary)``.

    Never includes raw SMTP response strings in ``exc_info`` when they could
    echo a recipient or sender address into logs or ``/drift/``.
    """
    stage = "http_post" if provider == "http" else "send_message"
    root: Exception = exc
    if isinstance(exc, _SmtpStageError):
        stage = exc.stage
        root = exc.cause

    if isinstance(root, smtplib.SMTPRecipientsRefused):
        codes = sorted({code for code, _ in root.recipients.values()})
        first_code = codes[0] if codes else None
        summary = f"SMTP {first_code} recipient refused" if first_code else "SMTP recipient refused"
        return "smtp_recipients_refused", stage, first_code, False, summary
    if isinstance(root, smtplib.SMTPAuthenticationError):
        return (
            "smtp_auth_failed",
            stage,
            root.smtp_code,
            False,
            f"SMTP {root.smtp_code} authentication failed",
        )
    if isinstance(root, smtplib.SMTPSenderRefused):
        return (
            "smtp_sender_refused",
            stage,
            root.smtp_code,
            False,
            f"SMTP {root.smtp_code} sender refused",
        )
    if isinstance(root, smtplib.SMTPDataError):
        return (
            "smtp_data_refused",
            stage,
            root.smtp_code,
            False,
            f"SMTP {root.smtp_code} message rejected",
        )
    if isinstance(root, smtplib.SMTPConnectError):
        return (
            "smtp_connect_failed",
            stage,
            root.smtp_code,
            True,
            f"SMTP {root.smtp_code} connect failed",
        )
    if isinstance(root, smtplib.SMTPServerDisconnected):
        cause = root.__cause__ or root.__context__
        if isinstance(cause, TimeoutError) or "timed out" in str(root).lower():
            return (
                "smtp_timeout",
                stage,
                None,
                True,
                f"SMTP timeout at {stage}",
            )
        return (
            "smtp_disconnected",
            stage,
            None,
            True,
            f"SMTP server disconnected at {stage}",
        )
    if isinstance(root, smtplib.SMTPResponseException):
        return (
            "smtp_response_error",
            stage,
            root.smtp_code,
            False,
            f"SMTP {root.smtp_code} error at {stage}",
        )
    if isinstance(root, smtplib.SMTPException):
        return (
            "smtp_error",
            stage,
            None,
            True,
            f"{type(root).__name__} at {stage}",
        )
    if isinstance(root, ssl.SSLError):
        detail = str(root).strip() or type(root).__name__
        return "smtp_tls_error", stage, None, True, f"TLS error at {stage}: {detail}"
    if isinstance(root, TimeoutError):
        detail = str(root).strip()
        summary = f"SMTP timeout at {stage}: {detail}" if detail else f"SMTP timeout at {stage}"
        return "smtp_timeout", stage, None, True, summary
    if isinstance(root, _HttpRelayStatusError):
        return (
            "http_status_error",
            "http_post",
            root.status_code,
            False,
            f"HTTP {root.status_code}",
        )
    if isinstance(root, httpx.TimeoutException):
        detail = str(root).strip() or type(root).__name__
        return "http_timeout", "http_post", None, True, f"HTTP relay timeout: {detail}"
    if isinstance(root, httpx.HTTPError):
        detail = str(root).strip() or type(root).__name__
        return "http_transport_error", "http_post", None, True, f"HTTP relay error: {detail}"
    if isinstance(root, OSError):
        detail = str(root).strip() or type(root).__name__
        return "network_error", stage, None, True, f"Network error at {stage}: {detail}"
    # Guard refusal or explicit RuntimeError (may mention reason only, never raw recipient).
    summary = str(root)[:500] or type(root).__name__
    return "mail_guard_or_runtime", stage, None, False, summary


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
    inline_images: Sequence[InlineImage] = (),
    reply_to: str | None = None,
    bcc_email: str | None = None,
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
        logger.warning(
            "EEA document mail send rejected: no EEA_DOC_MAIL_* transport configured "
            "(set EEA_DOC_MAIL_SMTP_HOST/EEA_DOC_MAIL_SMTP_FROM or "
            "EEA_DOC_MAIL_HTTP_URL/EEA_DOC_MAIL_HTTP_API_KEY)"
        )
        raise DocumentMailNotConfiguredError

    kind = (
        document_kind
        if isinstance(document_kind, DocumentEmailKind)
        else DocumentEmailKind(document_kind)
    )
    clean_recipient = _validate_email_address(recipient_email)
    clean_bcc: str | None = None
    if bcc_email and bcc_email.strip():
        candidate = _validate_email_address(bcc_email, field_label="blindkopi-adressen")
        if candidate.lower() != clean_recipient.lower():
            clean_bcc = candidate
    clean_subject = _header_safe(subject)[:255]
    if not clean_subject:
        from myntos.domain.faktura.portal_errors import InvalidPortalRequestError

        raise InvalidPortalRequestError("emnefeltet kan ikke være tomt")

    sender_email = (
        resolved.effective_smtp_from if provider == "smtp" else resolved.effective_http_from
    )
    if not sender_email:  # pragma: no cover - guarded by provider != "none"
        raise DocumentMailNotConfiguredError

    clean_reply_to: str | None = None
    if reply_to and reply_to.strip():
        clean_reply_to = _validate_email_address(reply_to, field_label="svaradressen")

    message = build_document_mime_message(
        sender_email=sender_email,
        sender_name=sender_name or resolved.eea_doc_mail_smtp_from_name or brand_name(),
        recipient_email=clean_recipient,
        subject=clean_subject,
        text_body=text_body,
        html_body=html_body,
        reply_to=clean_reply_to,
        bcc_email=clean_bcc,
        attachments=attachments,
        inline_images=inline_images,
    )

    error_text: str | None = None
    sent = False
    partial_refusals = 0
    started = time.monotonic()
    if is_recipient_suppressed(clean_recipient):
        logger.warning(
            "EEA document email suppressed (recent bounce): company_id=%s kind=%s ref=%s",
            company_id,
            kind.value,
            document_ref_id,
        )
        error_text = (
            "Mottakeradressen er midlertidig sperret etter tidligere permanent retur (bounce)."
        )
    else:
        try:
            if provider == "smtp":
                refused = await asyncio.to_thread(_deliver_smtp, message, resolved)
                if refused:
                    partial_refusals = len(refused)
                    refused_lower = {
                        addr.lower(): (code, msg) for addr, (code, msg) in refused.items()
                    }
                    for addr, (code, _msg) in refused.items():
                        if isinstance(code, int) and 500 <= code < 600:
                            record_recipient_bounce(addr)
                    refused_codes = sorted({code for code, _ in refused.values()})
                    logger.warning(
                        "EEA document email partially refused via smtp: company_id=%s kind=%s "
                        "ref=%s refused_count=%d smtp_codes=%s has_bcc=%s message_id=%s",
                        company_id,
                        kind.value,
                        document_ref_id,
                        partial_refusals,
                        refused_codes,
                        clean_bcc is not None,
                        message["Message-ID"],
                    )
                    if clean_recipient.lower() in refused_lower:
                        rc_code, _ = refused_lower[clean_recipient.lower()]
                        error_text = f"Mottakeradressen ble avvist av posttjeneren (SMTP {rc_code})"
                        sent = False
                    else:
                        # Primary customer address succeeded; only the optional BCC was refused.
                        sent = True
                        if clean_bcc is not None and clean_bcc.lower() in refused_lower:
                            bcc_code, _ = refused_lower[clean_bcc.lower()]
                            error_text = (
                                "Sendt til kunden, men blindkopi (BCC) ble avvist "
                                f"(SMTP {bcc_code})"
                            )
                else:
                    sent = True
            else:
                await _deliver_http(
                    message=message,
                    sender_email=sender_email,
                    recipient_email=clean_recipient,
                    reply_to=clean_reply_to,
                    bcc_email=clean_bcc,
                    subject=clean_subject,
                    text_body=text_body,
                    html_body=html_body,
                    attachments=attachments,
                    inline_images=inline_images,
                    settings=resolved,
                )
                sent = True
            duration_ms = round((time.monotonic() - started) * 1000)
            logger.info(
                "EEA document email %s via %s: company_id=%s kind=%s ref=%s "
                "duration_ms=%d attachments=%d inline_images=%d has_bcc=%s has_reply_to=%s "
                "partial_refusals=%d message_id=%s",
                "sent" if sent else "failed_primary_refused",
                provider,
                company_id,
                kind.value,
                document_ref_id,
                duration_ms,
                len(attachments),
                len(inline_images),
                clean_bcc is not None,
                clean_reply_to is not None,
                partial_refusals,
                message["Message-ID"],
            )
        except (OSError, smtplib.SMTPException, httpx.HTTPError, RuntimeError) as exc:
            duration_ms = round((time.monotonic() - started) * 1000)
            category, stage, status_code, include_exc_info, summary = _classify_delivery_failure(
                exc, provider=provider
            )
            root_exc = exc.cause if isinstance(exc, _SmtpStageError) else exc
            if isinstance(root_exc, smtplib.SMTPRecipientsRefused):
                for addr, (code, _msg) in root_exc.recipients.items():
                    if isinstance(code, int) and 500 <= code < 600:
                        record_recipient_bounce(addr)
            error_text = summary[:500]
            if include_exc_info:
                logger.error(
                    "EEA document email failed via %s: company_id=%s kind=%s ref=%s "
                    "category=%s stage=%s status_code=%s duration_ms=%d error_type=%s",
                    provider,
                    company_id,
                    kind.value,
                    document_ref_id,
                    category,
                    stage,
                    status_code,
                    duration_ms,
                    type(root_exc).__name__,
                    exc_info=root_exc,
                )
            else:
                logger.error(
                    "EEA document email failed via %s: company_id=%s kind=%s ref=%s "
                    "category=%s stage=%s status_code=%s duration_ms=%d error_type=%s",
                    provider,
                    company_id,
                    kind.value,
                    document_ref_id,
                    category,
                    stage,
                    status_code,
                    duration_ms,
                    type(root_exc).__name__,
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
    return DocumentMailResult(
        log=log_row,
        sent=sent,
        provider=provider,
        error=error_text,
        partial_refusals=partial_refusals,
    )


from myntos.core.doc_mail_reminders import (  # noqa: E402
    EeaReminderMailResult as EeaReminderMailResult,
)
from myntos.core.doc_mail_reminders import (  # noqa: E402
    send_eea_reminder_email as send_eea_reminder_email,
)
