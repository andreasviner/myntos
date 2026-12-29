"""Lightweight EEA-only proactive reminder email delivery (no invoice log FK).

Proactive statutory deadline reminders belong inside the EEA alongside business
documents (:mod:`myntos.core.doc_mail`) and therefore **never** route through
Cloudflare Email Sending (:mod:`myntos.core.mail`), which carries no EEA-only
processing promise and is reserved strictly for account lifecycle messages.

Unlike :func:`~myntos.core.doc_mail.send_document_email`, reminder emails are
not tied to a ``DocumentEmailLog`` invoice/quote foreign key (their at-most-once
deduplication lives in ``notification_delivery_log``). This module reuses the
exact same ``EEA_DOC_MAIL_*`` SMTP/HTTP transports, MIME builder, bounce
tracking, and outbound mail reputation guard, adds RFC 3834 ``Auto-Submitted``
and RFC 8058 ``List-Unsubscribe`` / ``List-Unsubscribe-Post`` one-click headers,
and silently returns ``sent=False`` when no EEA transport is configured.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

import httpx

from myntos.core import doc_mail
from myntos.core.brand import brand_name
from myntos.core.config import Settings, get_settings
from myntos.core.mail import _wire_address_key
from myntos.core.mail_guard import guard_outbound_mail, record_recipient_bounce
from myntos.core.urls import safe_https_url
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError

logger = logging.getLogger(__name__)

_TRANSIENT_FAILURE_CATEGORIES: frozenset[str] = frozenset(
    {
        "smtp_timeout",
        "smtp_disconnected",
        "smtp_connect_failed",
        "http_timeout",
        "http_transport_error",
        "network_error",
    }
)


@dataclass(frozen=True, slots=True)
class EeaReminderMailResult:
    """Outcome of one EEA proactive reminder email delivery attempt."""

    sent: bool
    provider: Literal["smtp", "http", "none"]
    error: str | None = None
    transient: bool = False


def _safe_unsubscribe_url(raw_url: str, *, environment: str) -> str | None:
    """Validate an RFC 8058 ``List-Unsubscribe`` URI to prevent angle-bracket/header breakout."""
    cleaned = raw_url.strip()
    if not cleaned or any(ch in cleaned for ch in "<>,"):
        return None
    https_url = safe_https_url(cleaned)
    if https_url is not None:
        return https_url
    if environment == "production":
        return None
    if any(
        ord(ch) < 0x20
        or 0x7F <= ord(ch) <= 0x9F
        or 0xD800 <= ord(ch) <= 0xDFFF
        or ch in "\u0085\u2028\u2029"
        or ch.isspace()
        for ch in cleaned
    ):
        return None
    if "\\" in cleaned.split("?", 1)[0].split("#", 1)[0]:
        return None
    try:
        parsed = urlparse(cleaned)
        _ = parsed.port
    except ValueError:
        return None
    host = parsed.hostname or ""
    if (
        parsed.scheme.lower() == "http"
        and host
        and parsed.username is None
        and parsed.password is None
        and doc_mail._is_loopback_host(host)
    ):
        return cleaned
    return None


def _is_transient_failure(category: str, status_code: int | None) -> bool:
    if category in _TRANSIENT_FAILURE_CATEGORIES:
        return True
    if category == "http_status_error" and status_code is not None:
        return status_code == 429 or status_code >= 500
    if category.startswith("smtp_") and status_code is not None:
        return 400 <= status_code < 500
    return False


async def send_eea_reminder_email(
    *,
    recipient_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    inline_images: Sequence[doc_mail.InlineImage] = (),
    list_unsubscribe_url: str | None = None,
    sender_name: str | None = None,
    settings: doc_mail.EeaDocMailSettings | None = None,
    app_settings: Settings | None = None,
) -> EeaReminderMailResult:
    """Send one proactive reminder email strictly through ``EEA_DOC_MAIL_*``.

    - Never touches :mod:`myntos.core.mail` or Cloudflare Email Sending.
    - Silently returns ``EeaReminderMailResult(sent=False, provider="none")``
      when no EEA mail transport is configured.
    - Respects :mod:`myntos.core.mail_guard` (placeholder blocking, bounce
      suppression, MX checks, per-recipient and global circuit breakers) and
      records permanent 5xx SMTP recipient bounces.
    - Sets ``Auto-Submitted: auto-generated`` and RFC 8058 one-click
      ``List-Unsubscribe`` headers when ``list_unsubscribe_url`` is provided.
    - Never logs recipient email addresses or message content.
    """
    resolved = settings if settings is not None else doc_mail.get_eea_doc_mail_settings()
    provider = doc_mail.eea_doc_mail_provider(resolved)
    if provider == "none":
        return EeaReminderMailResult(sent=False, provider="none", error="not_configured")

    sender_email = (
        resolved.effective_smtp_from if provider == "smtp" else resolved.effective_http_from
    )
    if not sender_email:  # pragma: no cover - guarded by provider != "none"
        return EeaReminderMailResult(sent=False, provider="none", error="not_configured")

    try:
        clean_recipient = doc_mail._validate_email_address(recipient_email)
        clean_subject = doc_mail._header_safe(subject)[:255]
        if not clean_subject:
            raise InvalidPortalRequestError("emnefeltet kan ikke være tomt")
    except InvalidPortalRequestError:
        return EeaReminderMailResult(
            sent=False,
            provider=provider,
            error="invalid_recipient_or_subject",
            transient=False,
        )

    cfg = app_settings if app_settings is not None else get_settings()

    # Compose and validate the MIME message (including sender address and
    # attachment byte limits) before contacting DNS or reserving a mail_guard
    # quota slot, matching :mod:`myntos.core.mail`.
    # Use RFC 5322 § 2.1.1 max header line length (998) so long ASCII
    # ``List-Unsubscribe`` URLs are never RFC-2047 encoded (which breaks
    # RFC 8058 one-click unsubscribe in Gmail, Yahoo, and Apple Mail).
    try:
        message = doc_mail.build_document_mime_message(
            sender_email=sender_email,
            sender_name=sender_name or resolved.eea_doc_mail_smtp_from_name or brand_name(),
            recipient_email=clean_recipient,
            subject=clean_subject,
            text_body=text_body,
            html_body=html_body,
            inline_images=inline_images,
            max_line_length=998,
        )
    except InvalidPortalRequestError:
        return EeaReminderMailResult(
            sent=False,
            provider=provider,
            error="invalid_sender_or_recipient",
            transient=False,
        )
    message["Auto-Submitted"] = "auto-generated"
    if list_unsubscribe_url:
        clean_unsub = _safe_unsubscribe_url(list_unsubscribe_url, environment=cfg.environment)
        if clean_unsub:
            message["List-Unsubscribe"] = f"<{clean_unsub}>"
            message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        else:
            logger.warning("Ignoring invalid List-Unsubscribe URL on EEA reminder email")

    decision = await guard_outbound_mail(
        recipient=clean_recipient,
        subject=clean_subject,
        settings=cfg,
    )
    if not decision.allowed:
        reason = decision.reason or "blocked_by_mail_guard"
        # Temporary rate-limit / circuit-breaker throttles (e.g. >30 reminders
        # in one minute on a deadline morning or >15/hr for an accountant with
        # many clients) must release the dedupe claim so the next scheduled
        # sweep retries cleanly, whereas permanent blocks and bounce
        # suppressions remain non-transient.
        return EeaReminderMailResult(
            sent=False,
            provider=provider,
            error=reason,
            transient=reason.startswith("throttled:"),
        )

    started = time.monotonic()
    try:
        if provider == "smtp":
            refused = await asyncio.to_thread(doc_mail._deliver_smtp, message, resolved)
            if refused:
                refused_lower = {
                    _wire_address_key(addr): (code, msg) for addr, (code, msg) in refused.items()
                }
                recipient_key = _wire_address_key(clean_recipient)
                if recipient_key in refused_lower:
                    rc_code, _ = refused_lower[recipient_key]
                    if isinstance(rc_code, int) and 500 <= rc_code < 600:
                        record_recipient_bounce(clean_recipient, settings=cfg)
                    logger.warning(
                        "EEA reminder email refused via smtp: smtp_code=%d message_id=%s",
                        rc_code,
                        message["Message-ID"],
                    )
                    return EeaReminderMailResult(
                        sent=False,
                        provider="smtp",
                        error=f"SMTP {rc_code} recipient refused",
                        transient=400 <= rc_code < 500,
                    )
        else:
            await doc_mail._deliver_http(
                message=message,
                sender_email=sender_email,
                recipient_email=clean_recipient,
                subject=clean_subject,
                text_body=text_body,
                html_body=html_body,
                attachments=(),
                inline_images=inline_images,
                settings=resolved,
            )
        duration_ms = round((time.monotonic() - started) * 1000)
        logger.info(
            "EEA reminder email sent via %s: duration_ms=%d message_id=%s",
            provider,
            duration_ms,
            message["Message-ID"],
        )
        return EeaReminderMailResult(sent=True, provider=provider)
    except (OSError, smtplib.SMTPException, httpx.HTTPError, RuntimeError) as exc:
        duration_ms = round((time.monotonic() - started) * 1000)
        category, stage, status_code, include_exc_info, summary = (
            doc_mail._classify_delivery_failure(exc, provider=provider)
        )
        root_exc = exc.cause if isinstance(exc, doc_mail._SmtpStageError) else exc
        if (
            isinstance(root_exc, smtplib.SMTPRecipientsRefused)
            and status_code is not None
            and 500 <= status_code < 600
        ):
            record_recipient_bounce(clean_recipient, settings=cfg)

        transient = _is_transient_failure(category, status_code)
        if isinstance(root_exc, doc_mail._NonDeliverableDomainError):
            logger.warning(
                "EEA reminder email blocked (non-deliverable domain) via %s: "
                "category=%s stage=%s duration_ms=%d",
                provider,
                category,
                stage,
                duration_ms,
            )
        elif include_exc_info:
            logger.error(
                "EEA reminder email failed via %s: category=%s stage=%s status_code=%s "
                "duration_ms=%d error_type=%s",
                provider,
                category,
                stage,
                status_code,
                duration_ms,
                type(root_exc).__name__,
                exc_info=root_exc,
            )
        else:
            logger.error(
                "EEA reminder email failed via %s: category=%s stage=%s status_code=%s "
                "duration_ms=%d error_type=%s",
                provider,
                category,
                stage,
                status_code,
                duration_ms,
                type(root_exc).__name__,
            )
        return EeaReminderMailResult(
            sent=False,
            provider=provider,
            error=summary[:500],
            transient=transient,
        )
