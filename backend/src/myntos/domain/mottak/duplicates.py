"""Deterministic duplicate detection for Mottatt (email receipts & direct uploads).

Design invariant:
- Legitimate Mottatt items (confirmed emails, allowed attachments, direct uploads)
  are **never** silently dropped on a new ``Message-ID``. Instead they are stored
  and flagged with ``possible_duplicate_*`` so the user or accountant can verify
  and dismiss them with one click.
- Exact-content repeats arriving inside unconfirmed ``Søppelpost`` (``status=spam``)
  *are* collapsed via :func:`find_duplicate_in_spam` so spam blasts cannot flood
  the quarantine tab with identical rows.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger.models import Company
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus

DuplicateReason = Literal[
    "same_file",
    "same_email_body",
    "same_invoice_number",
    "same_amount_and_date",
]

ACTIVE_MOTTATT_STATUSES = (MailDocumentStatus.NY, MailDocumentStatus.BOKFORT)

_BODY_FINGERPRINT_WINDOW_DAYS = 30
_MIN_BODY_FINGERPRINT_CHARS = 24

_FWD_PREFIX_RE = re.compile(r"^(?:(?:fwd?|re|sv|vs)\s*:\s*)+", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_INV_NO_CLEAN_RE = re.compile(r"[\s\-_/]+")

# Forwarding dividers and headers added by mail clients (Gmail, Outlook, Apple Mail)
# when a user manually forwards the same receipt twice at different times.
_FWD_DIVIDER_RE = re.compile(
    r"^(?:[-_=]{4,}.*|begin forwarded message\s*:?|videresendt melding\s*:?"
    r"|opprinnelig melding\s*:?|original message\s*:?)$",
    re.IGNORECASE,
)
_ALWAYS_MAIL_HEADER_RE = re.compile(
    r"^(?:from|fra|to|til|cc|kopi|bcc|sent|sendt|subject|emne|reply-to|svar til)\s*:",
    re.IGNORECASE,
)
_DATE_MAIL_HEADER_RE = re.compile(r"^(?:date|dato)\s*:", re.IGNORECASE)


@dataclass(frozen=True)
class DuplicateMatch:
    """Existing Mottatt item or active booked voucher matching an incoming document."""

    reason: DuplicateReason
    mail_id: int | None = None
    voucher_id: int | None = None


def _normalise_subject(subject: str) -> str:
    stripped = _FWD_PREFIX_RE.sub("", (subject or "").strip()).strip()
    return _WS_RE.sub(" ", stripped).lower()


def _strip_forwarding_noise(body_text: str) -> str:
    """Remove mail-client forwarding dividers and header lines while keeping receipt text."""
    kept: list[str] = []
    in_header_block = True
    for raw_line in (body_text or "").splitlines():
        line = _WS_RE.sub(" ", raw_line).strip()
        if not line:
            in_header_block = False
            continue
        if _FWD_DIVIDER_RE.match(line):
            in_header_block = True
            continue
        if _ALWAYS_MAIL_HEADER_RE.match(line):
            in_header_block = True
            continue
        if in_header_block and _DATE_MAIL_HEADER_RE.match(line):
            continue
        in_header_block = False
        kept.append(line)
    return _WS_RE.sub(" ", " ".join(kept)).strip().lower()


def compute_body_fingerprint(*, subject: str, body_text: str) -> str | None:
    """Stable SHA-256 fingerprint of an email receipt body, ignoring forwarding headers.

    Returns ``None`` when the cleaned body is shorter than 24 characters so generic
    short messages (e.g. «Se vedlagt») never trigger false-positive duplicate warnings.
    """
    norm_body = _strip_forwarding_noise(body_text)
    if len(norm_body) < _MIN_BODY_FINGERPRINT_CHARS:
        return None
    norm_subject = _normalise_subject(subject)
    payload = f"{norm_subject}\n{norm_body}".encode()
    return hashlib.sha256(payload).hexdigest()


def _normalise_invoice_number(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = _INV_NO_CLEAN_RE.sub("", value.strip().lower())
    return cleaned if len(cleaned) >= 3 else None


def _normalise_vendor(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = _WS_RE.sub(" ", value.strip().lower())
    return cleaned if len(cleaned) >= 2 else None


async def find_duplicate_in_spam(
    db: AsyncSession,
    *,
    company_id: int,
    body_fingerprint: str | None,
    sender_email: str,
    subject: str,
    body_excerpt: str | None,
    sha256: str | None = None,
) -> IncomingMailDocument | None:
    """Return an existing active ``Søppelpost`` row matching this spam email, if any.

    Used exclusively to collapse identical repeats inside ``Søppelpost`` before
    spending PDF-rendering or object-storage work. Never touches ``ny`` or
    ``bokfort`` rows.
    """
    predicates = []
    if sha256:
        predicates.append(IncomingMailDocument.sha256 == sha256)
    if body_fingerprint:
        predicates.append(IncomingMailDocument.body_fingerprint == body_fingerprint)
    if predicates:
        match = await db.scalar(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.status == MailDocumentStatus.SPAM,
                or_(*predicates),
            )
            .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
            .limit(1)
        )
        if match is not None:
            return match

    # Short spam emails (< 24 chars, so body_fingerprint is None): collapse only
    # when sender + subject + plain-text excerpt all match an existing spam row.
    if body_fingerprint is None:
        short_match: IncomingMailDocument | None = await db.scalar(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.status == MailDocumentStatus.SPAM,
                func.lower(IncomingMailDocument.sender_email) == sender_email.strip().lower(),
                IncomingMailDocument.subject == subject,
                IncomingMailDocument.body_excerpt == body_excerpt,
            )
            .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
            .limit(1)
        )
        return short_match
    return None


async def find_possible_duplicate(
    db: AsyncSession,
    *,
    company: Company,
    sha256: str,
    body_fingerprint: str | None = None,
    hint_vendor: str | None = None,
    hint_invoice_number: str | None = None,
    hint_gross_amount: Decimal | None = None,
    hint_date: date | None = None,
    exclude_mail_id: int | None = None,
    now: datetime | None = None,
) -> DuplicateMatch | None:
    """Check whether an incoming Mottatt document matches an existing item or booked voucher.

    Checks run in strict company isolation (``company.id``) and priority order:
    1. Exact file SHA-256 in active Mottatt (``ny`` / ``bokfort``).
    2. Exact file SHA-256 on any live non-reversed voucher (follows correction chains).
    3. Exact ``body_fingerprint`` in active Mottatt within the last 30 days.
    4. Same normalised vendor + invoice number in active Mottatt.
    5. Same vendor + exact gross amount + document date in active Mottatt.
    """
    moment = now or utc_now()
    exclude_clause = (
        [IncomingMailDocument.id != exclude_mail_id] if exclude_mail_id is not None else []
    )

    # 1. Identical file already in Mottatt (unbooked or booked).
    existing_file = await db.scalar(
        select(IncomingMailDocument)
        .where(
            IncomingMailDocument.company_id == company.id,
            IncomingMailDocument.status.in_(ACTIVE_MOTTATT_STATUSES),
            IncomingMailDocument.sha256 == sha256,
            *exclude_clause,
        )
        .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
        .limit(1)
    )
    if existing_file is not None:
        return DuplicateMatch(
            reason="same_file",
            mail_id=existing_file.id,
            voucher_id=existing_file.voucher_id,
        )

    # 2. Identical file already archived on a live booked voucher (e.g. uploaded directly).
    voucher_hits = await bilag_service.find_duplicate_attachments(
        db, company=company, digests=[sha256]
    )
    if voucher_hits:
        return DuplicateMatch(
            reason="same_file",
            mail_id=None,
            voucher_id=voucher_hits[0].voucher_id,
        )

    # 3. Same email receipt body forwarded twice (rendered PDFs differ in timestamp).
    if body_fingerprint:
        since = moment - timedelta(days=_BODY_FINGERPRINT_WINDOW_DAYS)
        existing_body = await db.scalar(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.status.in_(ACTIVE_MOTTATT_STATUSES),
                IncomingMailDocument.body_fingerprint == body_fingerprint,
                IncomingMailDocument.received_at >= since,
                *exclude_clause,
            )
            .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
            .limit(1)
        )
        if existing_body is not None:
            return DuplicateMatch(
                reason="same_email_body",
                mail_id=existing_body.id,
                voucher_id=existing_body.voucher_id,
            )

    norm_vendor = _normalise_vendor(hint_vendor)
    if not norm_vendor:
        return None

    # 4. Same vendor + invoice number (normalised against spaces/hyphens).
    norm_inv = _normalise_invoice_number(hint_invoice_number)
    if norm_inv:
        inv_candidates = list(
            await db.scalars(
                select(IncomingMailDocument)
                .where(
                    IncomingMailDocument.company_id == company.id,
                    IncomingMailDocument.status.in_(ACTIVE_MOTTATT_STATUSES),
                    IncomingMailDocument.hint_invoice_number.is_not(None),
                    func.lower(IncomingMailDocument.hint_vendor) == norm_vendor,
                    *exclude_clause,
                )
                .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
                .limit(50)
            )
        )
        for candidate in inv_candidates:
            if _normalise_invoice_number(candidate.hint_invoice_number) == norm_inv:
                return DuplicateMatch(
                    reason="same_invoice_number",
                    mail_id=candidate.id,
                    voucher_id=candidate.voucher_id,
                )

    # 5. Same vendor + exact gross amount + document date.
    if hint_gross_amount is not None and hint_gross_amount > 0 and hint_date is not None:
        existing_amt = await db.scalar(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.status.in_(ACTIVE_MOTTATT_STATUSES),
                IncomingMailDocument.hint_gross_amount == hint_gross_amount,
                IncomingMailDocument.hint_date == hint_date,
                func.lower(IncomingMailDocument.hint_vendor) == norm_vendor,
                *exclude_clause,
            )
            .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
            .limit(1)
        )
        if existing_amt is not None:
            return DuplicateMatch(
                reason="same_amount_and_date",
                mail_id=existing_amt.id,
                voucher_id=existing_amt.voucher_id,
            )

    return None
