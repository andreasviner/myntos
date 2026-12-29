"""Proactive statutory deadline email reminders strictly over EEA document mail.

Design invariants:
- **EEA-only transport:** every email goes strictly through
  :func:`myntos.core.doc_mail.send_eea_reminder_email` (``EEA_DOC_MAIL_*``),
  never through Cloudflare Email Sending (:mod:`myntos.core.mail`). When EEA
  document mail is not configured, the sweep returns immediately with zero DB
  queries.
- **Opt-in & strict fulfillment suppression:** users must explicitly enable
  ``deadline_email_enabled`` and hold a verified, active account. Reminders are
  never sent for fulfilled duties (``frist.done is True``: delivered MVA,
  A-melding, RF-1086, Skattemelding, Årsregnskap, or paid ``FORSKUDDSSKATT``),
  wound-up/closed/test companies, muted companies, or ``ansatt`` employees.
- **Zero accounting figures:** emails carry only the company name, generic
  statutory deadline label, due date, direct link to ``/frister/``, and a
  prominent 1-click unsubscribe link.
- **Stateless 1-click unsubscribe (RFC 8058 + browser GET):** HMAC-SHA256
  tokens derived via HKDF from the deployment's root encryption secret(s)
  remain valid for 180 days (across key rotations) and require zero DB queries
  to reject forged or expired tokens.
- **At-most-once idempotency:** recorded in ``notification_delivery_log`` under
  ``dedupe_key = f"email:{user_id}:{company_id}:{event_key}"`` (separate from
  mobile push keys and automatically deleted on GDPR account erasure).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core import brand as core_brand
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.i18n import Language, normalize_language
from myntos.db.session import run_uninterruptible
from myntos.domain.frister.rules import Kind
from myntos.domain.identity.invitation_mail import _first_name
from myntos.domain.identity.models import CompanyMembership, User
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.mva.models import MvaSecondNaering
from myntos.domain.notifications import deadlines as deadline_rules
from myntos.domain.notifications._psd2_eligibility import (
    role_has_ledger_read as _role_has_ledger_read,
)
from myntos.domain.notifications.models import (
    DEFAULT_DEADLINE_EMAIL_STAGES_CSV,
    DeliveryStatus,
    NotificationCategory,
    NotificationCompanyMute,
    NotificationDeliveryLog,
    NotificationPreference,
)
from myntos.domain.notifications.service._common import parse_deadline_email_stages
from myntos.domain.notifications.service.dispatch import _claim_dedupe_key
from myntos.domain.notifications.service.sweeps import _mva_period_types_for_company

logger = logging.getLogger(__name__)

UNSUBSCRIBE_TOKEN_PURPOSE = "deadline_email_unsubscribe"  # noqa: S105 - domain purpose tag
UNSUBSCRIBE_TOKEN_MAX_AGE_SECONDS = 180 * 24 * 60 * 60
_FUTURE_CLOCK_SKEW_SECONDS = 300
_UNSUBSCRIBE_HKDF_INFO = b"myntos.notifications.deadline_email_unsubscribe.v1"
_UNSUBSCRIBE_PATH = "/api/v1/account/notifications/deadline-email/unsubscribe"
_MAX_TOKEN_LEN = 512
_MAX_PG_INT32 = 2_147_483_647

_QUIET = "#5f6661"
_RULE = "#e8e8e3"


class UnsubscribeKeyNotConfiguredError(RuntimeError):
    """Production deployment lacks any root secret for HMAC unsubscribe signing."""


@dataclass(frozen=True, slots=True)
class RenderedDeadlineEmail:
    """Brand-aware, localized reminder email ready for EEA transport."""

    subject: str
    text_body: str
    html_body: str
    unsubscribe_url: str
    frister_url: str
    language: Language
    inline_images: tuple[doc_mail.InlineImage, ...]


@dataclass(frozen=True, slots=True)
class DeadlineEmailSweepSummary:
    """Zero-PII counts returned by :func:`sweep_deadline_emails`."""

    companies_checked: int = 0
    emails_sent: int = 0
    emails_skipped: int = 0
    emails_failed: int = 0


def resolve_email_language(preferred_language: str | None) -> Language:
    """Resolve user language clamped strictly to ``brand().supported_languages``."""
    lang = normalize_language(preferred_language)
    supported = ext.brand().supported_languages
    return lang if lang in supported else "nb"


def _derive_hmac_key(secret_material: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=_UNSUBSCRIBE_HKDF_INFO,
    ).derive(secret_material.encode("utf-8"))


def _candidate_signing_keys(settings: Settings | None = None) -> list[bytes]:
    """Derive primary + rotation-fallback HMAC keys from configured deployment secrets."""
    cfg = settings or get_settings()
    raw_secrets: list[str] = []

    def _add(val: str) -> None:
        cleaned = val.strip()
        if cleaned and cleaned not in raw_secrets:
            raw_secrets.append(cleaned)

    def _add_csv(val: str) -> None:
        for part in val.split(","):
            _add(part)

    _add(cfg.data_encryption_key)
    _add_csv(cfg.data_encryption_legacy_keys)
    _add(cfg.storage_encryption_key)
    _add_csv(cfg.storage_encryption_legacy_keys)
    _add(cfg.totp_encryption_key)
    _add(cfg.government_token_key)
    _add(cfg.webhook_encryption_key)
    _add(cfg.payroll_pii_encryption_key)

    if raw_secrets:
        return [_derive_hmac_key(secret) for secret in raw_secrets]

    if cfg.environment == "production":
        raise UnsubscribeKeyNotConfiguredError(
            "No root encryption key configured in production for deadline email unsubscribe signing"
        )

    # Non-production deterministic fallback so tests and local dev work without
    # manually provisioning Fernet env vars, while production fails closed.
    return [_derive_hmac_key(f"dev-only-unsubscribe:{cfg.database_url}")]


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes | None:
    if not encoded or len(encoded) > _MAX_TOKEN_LEN:
        return None
    pad = "=" * (-len(encoded) % 4)
    try:
        return base64.urlsafe_b64decode((encoded + pad).encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None


def mint_unsubscribe_token(
    user_id: int,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> str:
    """Mint a stateless HMAC-SHA256 1-click unsubscribe token for ``user_id``."""
    issued_at = int((now or utc_now()).timestamp())
    payload = json.dumps(
        {"p": UNSUBSCRIBE_TOKEN_PURPOSE, "u": int(user_id), "iat": issued_at},
        separators=(",", ":"),
    ).encode("utf-8")
    payload_b64 = _b64url_encode(payload)
    key = _candidate_signing_keys(settings)[0]
    sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_unsubscribe_token(
    token: str | None,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    max_age_seconds: int = UNSUBSCRIBE_TOKEN_MAX_AGE_SECONDS,
) -> int | None:
    """Validate ``token`` and return ``user_id``, or ``None`` if invalid/expired."""
    if not token or not isinstance(token, str):
        return None
    cleaned = token.strip()
    if not cleaned or len(cleaned) > _MAX_TOKEN_LEN or cleaned.count(".") != 1:
        return None
    payload_b64, _, sig_b64 = cleaned.partition(".")
    if not payload_b64 or not sig_b64:
        return None

    try:
        keys = _candidate_signing_keys(settings)
    except UnsubscribeKeyNotConfiguredError:
        logger.error("Cannot verify deadline email unsubscribe token: no signing key configured")
        return None

    sig_bytes = _b64url_decode(sig_b64)
    if sig_bytes is None or len(sig_bytes) != 32:
        return None

    payload_ascii = payload_b64.encode("ascii", errors="ignore")
    if payload_ascii.decode("ascii") != payload_b64:
        return None

    matched = any(
        hmac.compare_digest(hmac.new(key, payload_ascii, hashlib.sha256).digest(), sig_bytes)
        for key in keys
    )
    if not matched:
        return None

    raw_payload = _b64url_decode(payload_b64)
    if raw_payload is None:
        return None
    try:
        data = json.loads(raw_payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None

    purpose = data.get("p")
    uid = data.get("u")
    iat = data.get("iat")
    if purpose != UNSUBSCRIBE_TOKEN_PURPOSE:
        return None
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0 or uid > _MAX_PG_INT32:
        return None
    if not isinstance(iat, int) or isinstance(iat, bool):
        return None

    now_ts = int((now or utc_now()).timestamp())
    if iat > now_ts + _FUTURE_CLOCK_SKEW_SECONDS:
        return None
    if (now_ts - iat) > max_age_seconds:
        return None
    return uid


def build_unsubscribe_url(
    user_id: int,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> str:
    """Return the full HTTPS 1-click unsubscribe URL on this deployment's API host."""
    token = mint_unsubscribe_token(user_id, now=now, settings=settings)
    api_base = core_brand.public_api_url(settings)
    query = urlencode({"token": token})
    return f"{api_base}{_UNSUBSCRIBE_PATH}?{query}"


def build_frister_url(settings: Settings | None = None) -> str:
    """Return this deployment's ``/frister/`` web URL."""
    return f"{core_brand.public_website_url(settings)}/frister/"


def render_deadline_reminder_email(
    *,
    user: User,
    company_name: str,
    item: deadline_rules.DueDeadlineNotification,
    now: datetime,
    settings: Settings | None = None,
) -> RenderedDeadlineEmail:
    """Compose a brand-aware, zero-amount, bilingual deadline reminder email."""
    brand = ext.brand()
    lang = resolve_email_language(user.preferred_language)
    en = lang == "en"
    product = brand.name
    company_name = " ".join(company_name.split())
    now_oslo = deadline_rules.as_oslo(now)
    label = deadline_rules.display_label(item.frist, lang)
    deadline_nb = item.frist.deadline.strftime("%d.%m.%Y")
    deadline_en = item.frist.deadline.isoformat()
    is_payment = item.frist.kind is Kind.FORSKUDDSSKATT

    first = _first_name(user.full_name)
    greeting = (
        (f"Hi {first}," if first else "Hi,") if en else (f"Hei {first}," if first else "Hei,")
    )

    frister_url = build_frister_url(settings=settings)
    unsubscribe_url = build_unsubscribe_url(user.id, now=now, settings=settings)

    if en:
        if item.stage is deadline_rules.DeadlineStage.DELIVERABLE:
            subject = f"Ready to submit: {label} ({company_name})"
            lead = (
                f"{label} for {company_name} is now ready to submit in {product}. "
                f"The statutory deadline is {deadline_en}."
            )
        elif item.stage is deadline_rules.DeadlineStage.REMINDER_7D:
            subject = f"7 days left: {label} ({company_name})"
            lead = (
                f"The payment deadline for {label} ({company_name}) is {deadline_en} (in 7 days)."
                if is_payment
                else (
                    f"{label} for {company_name} has not been submitted yet. "
                    f"The statutory deadline is {deadline_en} (in 7 days)."
                )
            )
        elif item.stage is deadline_rules.DeadlineStage.REMINDER_24H:
            if now_oslo.date() >= item.frist.deadline:
                subject = f"Due today: {label} ({company_name})"
                lead = (
                    f"The payment deadline for {label} ({company_name}) is today ({deadline_en})."
                    if is_payment
                    else (
                        f"{label} for {company_name} has not been submitted yet. "
                        f"The deadline is today ({deadline_en}) at 23:59."
                    )
                )
            else:
                subject = f"Due tomorrow: {label} ({company_name})"
                lead = (
                    f"The payment deadline for {label} ({company_name}) is tomorrow "
                    f"({deadline_en})."
                    if is_payment
                    else (
                        f"{label} for {company_name} has not been submitted yet. "
                        f"The deadline is tomorrow ({deadline_en}) at 23:59."
                    )
                )
        else:
            subject = f"6 hours left: {label} ({company_name})"
            lead = (
                f"Urgent: The payment deadline for {label} ({company_name}) is tonight "
                f"({deadline_en})."
                if is_payment
                else (
                    f"Urgent: {label} for {company_name} has not been submitted yet. "
                    f"The deadline is tonight ({deadline_en}) at 23:59."
                )
            )
        note = (
            "If you have already paid and booked advance tax, or Skatteetaten has not assessed "
            "advance tax for this term, you can ignore this reminder."
            if is_payment
            else (
                "You will not receive any further reminders for this deadline once the filing "
                "has been submitted."
            )
        )
        company_row_label = "Company"
        deadline_row_label = "Deadline"
        cta_label = "Open deadlines"
        unsub_prompt = "Do you no longer want deadline reminders by email?"
        unsub_label = "Unsubscribe from deadline reminders (1 click)"
        sign_off = f"Best regards,\n{product}"
    else:
        if item.stage is deadline_rules.DeadlineStage.DELIVERABLE:
            subject = f"Klar til levering: {label} ({company_name})"
            lead = (
                f"{label} for {company_name} er nå klar til levering i {product}. "
                f"Lovpålagt frist er {deadline_nb}."
            )
        elif item.stage is deadline_rules.DeadlineStage.REMINDER_7D:
            subject = f"7 dager til frist: {label} ({company_name})"
            lead = (
                f"Betalingsfrist for {label} ({company_name}) er {deadline_nb} (om 7 dager)."
                if is_payment
                else (
                    f"{label} for {company_name} er ikke levert ennå. "
                    f"Lovpålagt frist er {deadline_nb} (om 7 dager)."
                )
            )
        elif item.stage is deadline_rules.DeadlineStage.REMINDER_24H:
            if now_oslo.date() >= item.frist.deadline:
                subject = f"Frist i dag: {label} ({company_name})"
                lead = (
                    f"Betalingsfristen for {label} ({company_name}) er i dag, {deadline_nb}."
                    if is_payment
                    else (
                        f"{label} for {company_name} er ikke levert ennå. "
                        f"Fristen utløper i dag, {deadline_nb}, kl. 23:59."
                    )
                )
            else:
                subject = f"Frist i morgen: {label} ({company_name})"
                lead = (
                    f"Betalingsfristen for {label} ({company_name}) er i morgen, {deadline_nb}."
                    if is_payment
                    else (
                        f"{label} for {company_name} er ikke levert ennå. "
                        f"Fristen utløper i morgen, {deadline_nb}, kl. 23:59."
                    )
                )
        else:
            subject = f"6 timer til frist: {label} ({company_name})"
            lead = (
                f"Haster: Betalingsfristen for {label} ({company_name}) utløper i kveld "
                f"({deadline_nb})."
                if is_payment
                else (
                    f"Haster: {label} for {company_name} er ikke levert ennå. "
                    f"Fristen utløper i kveld ({deadline_nb}) kl. 23:59."
                )
            )
        note = (
            "Har du allerede betalt og bokført forskuddsskatten, eller har ikke Skatteetaten "
            "fastsatt forskuddsskatt for denne terminen, kan du se bort fra påminnelsen."
            if is_payment
            else ("Du får ikke flere påminnelser for denne fristen så snart meldingen er levert.")
        )
        company_row_label = "Selskap"
        deadline_row_label = "Frist"
        cta_label = "Åpne frister"
        unsub_prompt = "Vil du ikke lenger motta fristpåminnelser på e-post?"
        unsub_label = "Meld av fristpåminnelser (ett klikk)"
        sign_off = f"Hilsen {product}"

    due_display = deadline_en if en else deadline_nb
    text_body = (
        f"{greeting}\n\n"
        f"{lead}\n\n"
        f"{company_row_label}: {company_name}\n"
        f"{deadline_row_label}: {due_display}\n\n"
        f"{cta_label}: {frister_url}\n\n"
        f"{note}\n\n"
        f"{sign_off}\n\n"
        f"---\n"
        f"{unsub_prompt}\n"
        f"{unsub_label}: {unsubscribe_url}\n"
    )

    ink = html.escape(brand.ink_color, quote=True)
    accent = html.escape(brand.accent_color, quote=True)
    btn = html.escape(brand.button_color, quote=True)
    cid = html.escape(brand.logo_cid, quote=True)
    width = int(brand.logo_width)
    safe_product = html.escape(product)
    safe_frister_url = html.escape(frister_url, quote=True)
    safe_unsub_url = html.escape(unsubscribe_url, quote=True)

    html_body = f"""<!doctype html>
<html lang="{lang}">
  <head>
    <meta charset="utf-8" />
    <meta name="color-scheme" content="light" />
    <meta name="supported-color-schemes" content="light" />
  </head>
  <body style="margin:0;padding:24px;background:#f6f6f4;
               font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
               color:{ink};line-height:1.55;">
    <div style="max-width:34rem;margin:0 auto;background:#fff;border:1px solid #e4e4df;
                border-radius:12px;padding:28px;">
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"
             style="margin:0 0 22px;border-collapse:collapse;">
        <tr>
          <td style="padding:0 10px 0 0;vertical-align:middle;">
            <img src="cid:{cid}" alt="{safe_product}" width="{width}" height="{width}"
                 style="display:block;width:{width}px;height:{width}px;border:0;" />
          </td>
          <td style="vertical-align:middle;font-size:1.35rem;font-weight:700;
                     letter-spacing:-0.01em;color:{ink};">{safe_product}</td>
        </tr>
      </table>
      <p style="margin:0 0 8px;font-size:0.95rem;color:{_QUIET};">{html.escape(greeting)}</p>
      <p style="margin:0 0 18px;font-size:1.05rem;font-weight:600;line-height:1.4;
                color:{ink};">{html.escape(lead)}</p>
      <table role="presentation" cellpadding="0" cellspacing="0" border="0"
             style="width:100%;margin:0 0 22px;border-collapse:collapse;
                    background:#fafaf8;border:1px solid {_RULE};border-radius:8px;">
        <tr>
          <td style="padding:10px 14px;font-size:0.85rem;color:{_QUIET};width:34%;">
            {html.escape(company_row_label)}
          </td>
          <td style="padding:10px 14px;font-size:0.92rem;font-weight:600;color:{ink};">
            {html.escape(company_name)}
          </td>
        </tr>
        <tr>
          <td style="padding:10px 14px;font-size:0.85rem;color:{_QUIET};
                     border-top:1px solid {_RULE};">
            {html.escape(deadline_row_label)}
          </td>
          <td style="padding:10px 14px;font-size:0.92rem;font-weight:600;color:{accent};
                     border-top:1px solid {_RULE};">
            {html.escape(due_display)}
          </td>
        </tr>
      </table>
      <p style="margin:0 0 20px;">
        <a href="{safe_frister_url}"
           style="display:inline-block;background:{btn};color:#fff;text-decoration:none;
                  padding:13px 22px;border-radius:8px;font-weight:600;font-size:1rem;"
           >{html.escape(cta_label)}</a>
      </p>
      <p style="margin:0 0 18px;font-size:0.86rem;color:{_QUIET};">{html.escape(note)}</p>
      <div style="margin:18px 0 0;padding-top:15px;border-top:1px solid {_RULE};">
        <p style="margin:0 0 8px;font-size:0.82rem;color:{_QUIET};">
          {html.escape(unsub_prompt)}
        </p>
        <p style="margin:0;font-size:0.85rem;">
          <a href="{safe_unsub_url}"
             style="color:{ink};font-weight:600;text-decoration:underline;"
             >{html.escape(unsub_label)}</a>
        </p>
      </div>
    </div>
  </body>
</html>
"""

    inline_images = (
        doc_mail.InlineImage(
            content_id=brand.logo_cid,
            filename=f"{brand.logo_cid}.png",
            data=core_brand.logo_png(),
            content_type="image/png",
        ),
    )
    return RenderedDeadlineEmail(
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        unsubscribe_url=unsubscribe_url,
        frister_url=frister_url,
        language=lang,
        inline_images=inline_images,
    )


def render_unsubscribe_html(*, success: bool, language: Language) -> str:
    """Render a standalone, brand-styled HTML confirmation or invalid-token page."""
    brand = ext.brand()
    lang = resolve_email_language(language)
    en = lang == "en"
    product = brand.name
    home_url = core_brand.public_website_url() + "/"
    ink = html.escape(brand.ink_color, quote=True)
    accent = html.escape(brand.accent_color, quote=True)
    btn = html.escape(brand.button_color, quote=True)
    safe_product = html.escape(product)
    safe_home = html.escape(home_url, quote=True)

    if success:
        title = (
            f"Unsubscribed from deadline emails | {product}"
            if en
            else f"Avmeldt fristpåminnelser | {product}"
        )
        heading = (
            "You are now unsubscribed from deadline email reminders"
            if en
            else "Du er nå meldt av fristpåminnelser på e-post"
        )
        body = (
            f"You will no longer receive proactive deadline reminders by email from {product}. "
            "You can turn them back on at any time in your account notification settings."
            if en
            else (
                f"Du vil ikke lenger motta fristpåminnelser på e-post fra {product}. "
                "Du kan når som helst slå dem på igjen i varslingsinnstillingene på kontoen din."
            )
        )
        cta = f"Back to {product}" if en else f"Tilbake til {product}"
    else:
        title = (
            f"Invalid unsubscribe link | {product}"
            if en
            else f"Ugyldig avmeldingslenke | {product}"
        )
        heading = (
            "This unsubscribe link is invalid or has expired"
            if en
            else "Avmeldingslenken er ugyldig eller utløpt"
        )
        body = (
            f"Sign in to {product} and open your account notification settings to manage "
            "deadline email reminders."
            if en
            else (
                f"Logg inn i {product} og åpne varslingsinnstillingene på kontoen din for å "
                "endre fristpåminnelser på e-post."
            )
        )
        cta = f"Open {product}" if en else f"Gå til {product}"

    return f"""<!doctype html>
<html lang="{lang}">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="robots" content="noindex, nofollow" />
    <title>{html.escape(title)}</title>
  </head>
  <body style="margin:0;padding:32px 16px;background:#f6f6f4;
               font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
               color:{ink};line-height:1.55;">
    <main style="max-width:32rem;margin:48px auto;background:#fff;border:1px solid #e4e4df;
                 border-radius:12px;padding:32px;">
      <p style="margin:0 0 14px;font-size:0.9rem;font-weight:700;letter-spacing:0.01em;
                color:{accent};">{safe_product}</p>
      <h1 style="margin:0 0 14px;font-size:1.35rem;line-height:1.3;color:{ink};">
        {html.escape(heading)}
      </h1>
      <p style="margin:0 0 24px;font-size:0.96rem;color:{_QUIET};">{html.escape(body)}</p>
      <a href="{safe_home}"
         style="display:inline-block;background:{btn};color:#fff;text-decoration:none;
                padding:11px 20px;border-radius:8px;font-weight:600;font-size:0.95rem;"
         >{html.escape(cta)}</a>
    </main>
  </body>
</html>
"""


async def unsubscribe_user_deadline_emails(
    db: AsyncSession,
    user_id: int,
) -> tuple[bool, Language | None]:
    """Turn off ``deadline_email_enabled`` for ``user_id`` (idempotent and race-safe).

    Returns ``(ok, user_preferred_language)``. If the user was already erased,
    returns ``(True, None)`` cleanly without inserting an orphan preference row.
    """
    user = await db.get(User, user_id)
    if user is None or user.deleted_at is not None:
        return True, None

    now = utc_now()
    prefs = await db.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user.id)
    )
    if prefs is None:
        candidate = NotificationPreference(
            user_id=user.id,
            deadline_email_enabled=False,
            deadline_email_stages=DEFAULT_DEADLINE_EMAIL_STAGES_CSV,
            updated_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
        except IntegrityError:
            prefs = await db.scalar(
                select(NotificationPreference).where(NotificationPreference.user_id == user.id)
            )
            if prefs is None:
                raise
            prefs.deadline_email_enabled = False
            prefs.updated_at = now
    elif prefs.deadline_email_enabled:
        prefs.deadline_email_enabled = False
        prefs.updated_at = now

    await db.flush()
    return True, resolve_email_language(user.preferred_language)


async def sweep_deadline_emails(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    doc_mail_settings: doc_mail.EeaDocMailSettings | None = None,
) -> DeadlineEmailSweepSummary:
    """Send proactive EEA deadline reminder emails for opted-in, verified users."""
    eea_cfg = (
        doc_mail_settings if doc_mail_settings is not None else doc_mail.get_eea_doc_mail_settings()
    )
    if not doc_mail.is_eea_doc_mail_configured(eea_cfg):
        return DeadlineEmailSweepSummary()

    cfg = settings or get_settings()

    # Fast-path: load only active, non-deleted, verified users who explicitly opted in.
    opted_in_rows = (
        await db.execute(
            select(User, NotificationPreference)
            .join(NotificationPreference, NotificationPreference.user_id == User.id)
            .where(
                NotificationPreference.deadline_email_enabled.is_(True),
                User.is_active.is_(True),
                User.deleted_at.is_(None),
                User.email_verified_at.is_not(None),
            )
        )
    ).all()
    if not opted_in_rows:
        return DeadlineEmailSweepSummary()

    users_by_id: dict[int, User] = {}
    prefs_by_user: dict[int, NotificationPreference] = {}
    for user, prefs in opted_in_rows:
        users_by_id[user.id] = user
        prefs_by_user[user.id] = prefs
    opted_in_ids = list(users_by_id.keys())

    # Open, non-test, non-wound-up companies with at least one opted-in non-employee member.
    membership_rows = (
        await db.execute(
            select(
                CompanyMembership.company_id,
                CompanyMembership.user_id,
                CompanyMembership.role,
            )
            .join(Company, Company.id == CompanyMembership.company_id)
            .where(
                CompanyMembership.user_id.in_(opted_in_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
                Company.wound_up_on.is_(None),
            )
        )
    ).all()

    members_by_company: dict[int, list[int]] = {}
    for cid, uid, role_str in membership_rows:
        if _role_has_ledger_read(role_str):
            members_by_company.setdefault(int(cid), []).append(int(uid))
    if not members_by_company:
        return DeadlineEmailSweepSummary()

    company_ids = sorted(members_by_company.keys())
    muted_pairs: set[tuple[int, int]] = {
        (int(uid), int(cid))
        for uid, cid in (
            await db.execute(
                select(
                    NotificationCompanyMute.user_id,
                    NotificationCompanyMute.company_id,
                ).where(
                    NotificationCompanyMute.user_id.in_(opted_in_ids),
                    NotificationCompanyMute.company_id.in_(company_ids),
                )
            )
        ).all()
    }

    companies = list(
        await db.scalars(
            select(Company).where(
                Company.id.in_(company_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
                Company.wound_up_on.is_(None),
            )
        )
    )
    if not companies:
        return DeadlineEmailSweepSummary()

    current = now or utc_now()
    today_oslo = deadline_rules.as_oslo(current).date()

    from myntos.domain.frister import service as frister_service

    frister_by_company = await frister_service.for_companies(db, companies, today_oslo)

    second_by_company = {
        row.company_id: row
        for row in await db.scalars(
            select(MvaSecondNaering).where(MvaSecondNaering.company_id.in_(company_ids))
        )
    }
    closed_years_by_company: dict[int, dict[int, datetime]] = {}
    for fy in await db.scalars(
        select(FinancialYear).where(
            FinancialYear.company_id.in_(company_ids),
            FinancialYear.closed_at.is_not(None),
        )
    ):
        if fy.closed_at is not None:
            closed_years_by_company.setdefault(fy.company_id, {})[fy.year] = fy.closed_at

    payroll_posted_by_company: dict[int, dict[tuple[int, int], datetime]] = {}
    payroll_rows = (
        await db.execute(
            select(
                PayrollRun.company_id,
                PayrollRun.year,
                PayrollRun.month,
                func.min(PayrollRun.posted_at),
            )
            .where(
                PayrollRun.company_id.in_(company_ids),
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRun.posted_at.is_not(None),
            )
            .group_by(PayrollRun.company_id, PayrollRun.year, PayrollRun.month)
        )
    ).all()
    for cid, yr, mo, first_posted in payroll_rows:
        if first_posted is not None:
            payroll_posted_by_company.setdefault(int(cid), {})[(int(yr), int(mo))] = first_posted

    # Pre-snapshot scalar company/user attributes before per-company commits so
    # ``expire_on_commit=True`` sessions never lazily reload expired ORM rows.
    company_work: list[tuple[int, str, list[deadline_rules.DueDeadlineNotification]]] = []
    for company in companies:
        frister = frister_by_company.get(company.id)
        if frister is None or not frister.frister:
            continue
        ctx = deadline_rules.CompanyDeadlineContext(
            company_id=company.id,
            wound_up_on=company.wound_up_on,
            mva_period_types=_mva_period_types_for_company(
                company, second_by_company.get(company.id)
            ),
            year_closed_at=closed_years_by_company.get(company.id, {}),
            payroll_posted_at=payroll_posted_by_company.get(company.id, {}),
        )
        due_items: list[deadline_rules.DueDeadlineNotification] = []
        for frist in frister.frister:
            if frist.done is True:
                continue
            due_items.extend(deadline_rules.evaluate_due_for_frist(frist, ctx, now=current))
        if due_items:
            company_work.append((company.id, company.name, due_items))

    user_snapshots: dict[int, tuple[User, list[str]]] = {}
    for uid, user in users_by_id.items():
        stages = parse_deadline_email_stages(prefs_by_user[uid].deadline_email_stages)
        # Detach scalar fields needed for rendering so commits do not expire them.
        snap_user = User(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            preferred_language=user.preferred_language,
        )
        user_snapshots[uid] = (snap_user, stages)

    sent_count = 0
    skipped_count = 0
    failed_count = 0

    for company_id, company_name, due_items in company_work:
        recipient_ids = [
            uid
            for uid in members_by_company.get(company_id, ())
            if (uid, company_id) not in muted_pairs and uid in user_snapshots
        ]
        if not recipient_ids:
            continue

        for item in due_items:
            for uid in recipient_ids:
                snap_user, selected_stages = user_snapshots[uid]
                if item.stage.value not in selected_stages:
                    continue

                claimed_log_id: int | None = None
                try:
                    dedupe_key = f"email:{uid}:{company_id}:{item.event_key}"
                    log_row = await _claim_dedupe_key(
                        db,
                        dedupe_key=dedupe_key,
                        user_id=uid,
                        company_id=company_id,
                        category=NotificationCategory.DEADLINES,
                        event_type=f"email_deadline_{item.stage.value}",
                    )
                    if log_row is None:
                        continue
                    claimed_log_id = log_row.id

                    try:
                        rendered = render_deadline_reminder_email(
                            user=snap_user,
                            company_name=company_name,
                            item=item,
                            now=current,
                            settings=cfg,
                        )
                    except UnsubscribeKeyNotConfiguredError:
                        logger.error(
                            "Skipping deadline email sweep: no signing key for unsubscribe links"
                        )
                        await db.delete(log_row)
                        await db.commit()
                        claimed_log_id = None
                        skipped_count += 1
                        continue

                    # Commit the dedupe claim before external EEA SMTP/HTTP I/O so no DB
                    # transaction or connection lock stays open across network calls and an
                    # exception on a later recipient can never roll back earlier deliveries.
                    await db.commit()

                    outcome = await doc_mail.send_eea_reminder_email(
                        recipient_email=snap_user.email,
                        subject=rendered.subject,
                        text_body=rendered.text_body,
                        html_body=rendered.html_body,
                        inline_images=rendered.inline_images,
                        list_unsubscribe_url=rendered.unsubscribe_url,
                        settings=eea_cfg,
                        app_settings=cfg,
                    )

                    async def _finalize_email_outcome(
                        _log_id: int = claimed_log_id,
                        _uid: int = uid,
                        _cid: int = company_id,
                        _outcome: doc_mail.EeaReminderMailResult = outcome,
                    ) -> str:
                        row = await db.scalar(
                            select(NotificationDeliveryLog)
                            .where(
                                NotificationDeliveryLog.id == _log_id,
                                NotificationDeliveryLog.user_id == _uid,
                                NotificationDeliveryLog.company_id == _cid,
                            )
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                        if _outcome.sent:
                            if row is not None:
                                row.status = DeliveryStatus.SENT.value
                            await db.commit()
                            return "sent"
                        if _outcome.provider == "none" or _outcome.transient:
                            if row is not None:
                                await db.delete(row)
                            await db.commit()
                            return "skipped" if _outcome.provider == "none" else "failed"
                        if row is not None:
                            row.status = DeliveryStatus.FAILED.value
                        await db.commit()
                        return "failed"

                    result_kind = await run_uninterruptible(_finalize_email_outcome())
                    claimed_log_id = None
                    if result_kind == "sent":
                        sent_count += 1
                    elif result_kind == "skipped":
                        skipped_count += 1
                    else:
                        failed_count += 1
                except BaseException as exc:

                    async def _mark_claimed_failed(
                        _log_id: int | None = claimed_log_id,
                        _company_id: int = company_id,
                    ) -> None:
                        await db.rollback()
                        if _log_id is not None:
                            try:
                                orphan = await db.scalar(
                                    select(NotificationDeliveryLog).where(
                                        NotificationDeliveryLog.id == _log_id,
                                        NotificationDeliveryLog.company_id == _company_id,
                                    )
                                )
                                if orphan is not None:
                                    orphan.status = DeliveryStatus.FAILED.value
                                    await db.commit()
                            except Exception:
                                await db.rollback()

                    await run_uninterruptible(_mark_claimed_failed())
                    if not isinstance(exc, Exception):
                        raise
                    failed_count += 1
                    logger.warning(
                        "Deadline email reminder sweep failed for company %d: %s",
                        company_id,
                        type(exc).__name__,
                        exc_info=True,
                    )

    return DeadlineEmailSweepSummary(
        companies_checked=len(companies),
        emails_sent=sent_count,
        emails_skipped=skipped_count,
        emails_failed=failed_count,
    )
