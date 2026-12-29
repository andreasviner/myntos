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
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import default as default_email_policy
from email.utils import formatdate, getaddresses, make_msgid
from typing import Literal
from urllib.parse import urlparse, urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.doc_mail_settings import (
    MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES as MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES,
)
from myntos.core.doc_mail_settings import (
    DocumentAttachment as DocumentAttachment,
)
from myntos.core.doc_mail_settings import (
    DocumentMailNotConfiguredError as DocumentMailNotConfiguredError,
)
from myntos.core.doc_mail_settings import (
    DocumentMailResult as DocumentMailResult,
)
from myntos.core.doc_mail_settings import (
    EeaDocMailSettings as EeaDocMailSettings,
)
from myntos.core.doc_mail_settings import (
    InlineImage as InlineImage,
)
from myntos.core.doc_mail_settings import (
    _default_not_configured_message as _default_not_configured_message,
)
from myntos.core.doc_mail_settings import (
    _is_loopback_host as _is_loopback_host,
)
from myntos.core.doc_mail_settings import (
    _parse_mime_type as _parse_mime_type,
)
from myntos.core.doc_mail_settings import (
    eea_doc_mail_provider as eea_doc_mail_provider,
)
from myntos.core.doc_mail_settings import (
    get_eea_doc_mail_settings as get_eea_doc_mail_settings,
)
from myntos.core.doc_mail_settings import (
    is_eea_doc_mail_configured as is_eea_doc_mail_configured,
)
from myntos.core.mail import _header_safe as _header_safe
from myntos.core.mail import _utf8_safe, _validate_address, _wire_address, _wire_address_key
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

logger = logging.getLogger(__name__)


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


class _NonDeliverableDomainError(RuntimeError):
    """Recipient or BCC targets a reserved/placeholder domain (logged at WARNING, not ERROR)."""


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
    clean_sender = _wire_address(
        _validate_email_address(sender_email, field_label="avsenderadressen")
    )
    clean_recipient = _wire_address(_validate_email_address(recipient_email))
    clean_bcc: str | None = None
    if bcc_email and bcc_email.strip():
        candidate = _wire_address(
            _validate_email_address(bcc_email, field_label="blindkopi-adressen")
        )
        if _wire_address_key(candidate) != _wire_address_key(clean_recipient):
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
            addr_spec=_wire_address(_validate_email_address(reply_to, field_label="svaradressen"))
        )

    total_attachment_bytes = sum(len(att.data) for att in attachments) + sum(
        len(img.data) for img in inline_images
    )
    if total_attachment_bytes > MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES:
        from myntos.domain.faktura.portal_errors import InvalidPortalRequestError

        max_mb = MAX_DOCUMENT_EMAIL_ATTACHMENTS_BYTES // (1024 * 1024)
        raise InvalidPortalRequestError(
            f"samlet størrelse på e-postvedlegg kan ikke overstige {max_mb} MB"
        )

    message.set_content(_utf8_safe(text_body))
    if html_body:
        message.add_alternative(_utf8_safe(html_body), subtype="html")
        if inline_images:
            html_part = message.get_body(preferencelist=("html",))
            if isinstance(html_part, EmailMessage):
                for image in inline_images:
                    maintype, subtype = _parse_mime_type(
                        image.content_type,
                        default_maintype="image",
                        default_subtype="jpeg",
                        required_maintype="image",
                    )
                    clean_cid = _header_safe(image.content_id).strip("<>")
                    if not clean_cid:
                        continue
                    html_part.add_related(
                        image.data,
                        maintype=maintype,
                        subtype=subtype,
                        cid=f"<{clean_cid}>",
                        filename=_header_safe(image.filename) or "firmalogo.jpg",
                    )

    for attachment in attachments:
        maintype, subtype = _parse_mime_type(
            attachment.content_type,
            default_maintype="application",
            default_subtype="octet-stream",
        )
        message.add_attachment(
            attachment.data,
            maintype=maintype,
            subtype=subtype,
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
    if (
        not settings.eea_doc_mail_smtp_use_tls
        and get_settings().environment == "production"
        and not _is_loopback_host(host)
    ):
        raise RuntimeError(
            "EEA_DOC_MAIL_SMTP_USE_TLS=false is forbidden for non-loopback SMTP in production"
        )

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
        raise _NonDeliverableDomainError("invalid recipient domain")
    for addr in to_addresses:
        problem = non_deliverable_reason(addr)
        if problem is not None:
            raise _NonDeliverableDomainError(problem)
    for addr in _extract_header_addresses(message, "Bcc"):
        bcc_problem = non_deliverable_reason(addr)
        if bcc_problem is not None:
            raise _NonDeliverableDomainError(bcc_problem)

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
    # Reject control characters, whitespace, and authority backslashes before
    # ``urlsplit`` so Python's silent ``\r``/``\n``/``\t`` stripping cannot
    # smuggle malformed URLs past host/scheme checks.
    if "\\" in url.split("?", 1)[0].split("#", 1)[0] or any(
        ord(ch) < 0x20
        or 0x7F <= ord(ch) <= 0x9F
        or 0xD800 <= ord(ch) <= 0xDFFF
        or ch in "\u0085\u2028\u2029"
        or ch.isspace()
        for ch in url
    ):
        raise RuntimeError("invalid EEA HTTP relay URL")
    try:
        parsed_url = urlsplit(url)
        _ = parsed_url.port
    except ValueError as err:
        raise RuntimeError("invalid EEA HTTP relay URL") from err
    scheme = parsed_url.scheme.lower()
    host = parsed_url.hostname or ""
    if (
        scheme not in ("http", "https")
        or not host
        or parsed_url.username is not None
        or parsed_url.password is not None
    ):
        raise RuntimeError("invalid EEA HTTP relay URL")
    if (
        scheme != "https"
        and get_settings().environment == "production"
        and not _is_loopback_host(host)
    ):
        raise RuntimeError(
            "plain HTTP EEA_DOC_MAIL_HTTP_URL is forbidden for non-loopback hosts in production"
        )
    problem = non_deliverable_reason(recipient_email)
    if problem is not None:
        raise _NonDeliverableDomainError(problem)
    if bcc_email:
        bcc_problem = non_deliverable_reason(bcc_email)
        if bcc_problem is not None:
            raise _NonDeliverableDomainError(bcc_problem)

    # Never embed Bcc inside the transmitted MIME text sent to HTTP relays;
    # deepcopy so the caller's message headers list is never mutated in place.
    wire_message = copy.deepcopy(message)
    del wire_message["Bcc"]

    safe_attachments = []
    for att in attachments:
        maintype, subtype = _parse_mime_type(
            att.content_type,
            default_maintype="application",
            default_subtype="octet-stream",
        )
        safe_attachments.append(
            {
                "filename": _header_safe(att.filename) or "dokument.pdf",
                "content_type": f"{maintype}/{subtype}",
                "content_base64": base64.b64encode(att.data).decode("ascii"),
            }
        )

    wire_sender = _wire_address(sender_email.strip())
    wire_recipient = _wire_address(recipient_email.strip())
    wire_reply_to = _wire_address(reply_to.strip()) if reply_to and reply_to.strip() else None
    wire_bcc = _wire_address(bcc_email.strip()) if bcc_email and bcc_email.strip() else None

    payload: dict[str, object] = {
        "from": wire_sender,
        "to": [wire_recipient],
        "subject": _header_safe(subject)[:255],
        "text": _utf8_safe(text_body),
        "mime_message": wire_message.as_string(),
        "attachments": safe_attachments,
    }
    if wire_reply_to:
        payload["reply_to"] = wire_reply_to
    if wire_bcc:
        payload["bcc"] = [wire_bcc]
    if html_body:
        payload["html"] = _utf8_safe(html_body)
    if inline_images:
        safe_inline_images = []
        for img in inline_images:
            clean_cid = _header_safe(img.content_id).strip("<>")
            if not clean_cid:
                continue
            maintype, subtype = _parse_mime_type(
                img.content_type,
                default_maintype="image",
                default_subtype="jpeg",
                required_maintype="image",
            )
            safe_inline_images.append(
                {
                    "content_id": clean_cid,
                    "filename": _header_safe(img.filename) or "firmalogo.jpg",
                    "content_type": f"{maintype}/{subtype}",
                    "content_base64": base64.b64encode(img.data).decode("ascii"),
                }
            )
        if safe_inline_images:
            payload["inline_images"] = safe_inline_images

    async with _http_client(settings.eea_doc_mail_http_timeout_seconds) as client:
        response = await client.post(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
    if not (200 <= response.status_code < 300):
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
        if _wire_address_key(candidate) != _wire_address_key(clean_recipient):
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

    app_settings = get_settings()
    recipient_suppressed = app_settings.mail_guard_enabled and is_recipient_suppressed(
        clean_recipient
    )
    bcc_suppressed = False
    effective_bcc = clean_bcc
    if (
        not recipient_suppressed
        and clean_bcc is not None
        and app_settings.mail_guard_enabled
        and is_recipient_suppressed(clean_bcc)
    ):
        bcc_suppressed = True
        effective_bcc = None
        logger.warning(
            "EEA document email BCC suppressed (recent bounce): company_id=%s kind=%s ref=%s",
            company_id,
            kind.value,
            document_ref_id,
        )

    message = build_document_mime_message(
        sender_email=sender_email,
        sender_name=sender_name or resolved.eea_doc_mail_smtp_from_name or brand_name(),
        recipient_email=clean_recipient,
        subject=clean_subject,
        text_body=text_body,
        html_body=html_body,
        reply_to=clean_reply_to,
        bcc_email=effective_bcc,
        attachments=attachments,
        inline_images=inline_images,
    )

    error_text: str | None = None
    sent = False
    partial_refusals = 0
    started = time.monotonic()
    if recipient_suppressed:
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
                        _wire_address_key(addr): (code, msg)
                        for addr, (code, msg) in refused.items()
                    }
                    for addr, (code, _msg) in refused.items():
                        if isinstance(code, int) and 500 <= code < 600:
                            record_recipient_bounce(addr, settings=app_settings)
                    refused_codes = sorted({code for code, _ in refused.values()})
                    logger.warning(
                        "EEA document email partially refused via smtp: company_id=%s kind=%s "
                        "ref=%s refused_count=%d smtp_codes=%s has_bcc=%s message_id=%s",
                        company_id,
                        kind.value,
                        document_ref_id,
                        partial_refusals,
                        refused_codes,
                        effective_bcc is not None,
                        message["Message-ID"],
                    )
                    recipient_key = _wire_address_key(clean_recipient)
                    if recipient_key in refused_lower:
                        rc_code, _ = refused_lower[recipient_key]
                        error_text = f"Mottakeradressen ble avvist av posttjeneren (SMTP {rc_code})"
                        sent = False
                    else:
                        # Primary customer address succeeded; only the optional BCC was refused.
                        sent = True
                        if (
                            effective_bcc is not None
                            and _wire_address_key(effective_bcc) in refused_lower
                        ):
                            bcc_code, _ = refused_lower[_wire_address_key(effective_bcc)]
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
                    bcc_email=effective_bcc,
                    subject=clean_subject,
                    text_body=text_body,
                    html_body=html_body,
                    attachments=attachments,
                    inline_images=inline_images,
                    settings=resolved,
                )
                sent = True
            if sent and bcc_suppressed and error_text is None:
                error_text = (
                    "Sendt til kunden, men blindkopi (BCC) ble hoppet over etter tidligere "
                    "permanent retur (bounce)."
                )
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
                effective_bcc is not None,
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
                        record_recipient_bounce(addr, settings=app_settings)
            error_text = summary[:500]
            if isinstance(root_exc, _NonDeliverableDomainError):
                logger.warning(
                    "EEA document email blocked (non-deliverable domain) via %s: "
                    "company_id=%s kind=%s ref=%s",
                    provider,
                    company_id,
                    kind.value,
                    document_ref_id,
                )
            elif include_exc_info:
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
