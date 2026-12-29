"""Revocable per-company iCal (.ics) subscription feed for statutory deadlines.

Calendar apps (Apple Calendar, Google Calendar, Outlook) subscribe to an ``.ics``
URL without cookies or bearer headers. Each company may activate at most one
feed credential (:class:`CompanyCalendarFeed`): a 256-bit random token returned
once on creation or rotation and stored solely as a SHA-256 hex digest.

The rendered RFC 5545 calendar carries only statutory deadline dates, labels,
recipient names, company name/orgnr, and 7-day / 1-day ``VALARM`` reminders. It
deliberately never exposes accounting figures, tax amounts, bank balances, or
voucher data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.domain.frister import rules, service
from myntos.domain.frister.models import CompanyCalendarFeed
from myntos.domain.ledger.models import Company

TOKEN_PREFIX = "myntos_cal_"  # noqa: S105 - public URL token prefix, not a password
_MAX_TOKEN_LENGTH = 128
_MAX_LINE_OCTETS = 75
# RFC 5545 § 3.3.11 forbids C0 control characters (except HTAB/LF/CR) and DEL in TEXT.
_ICS_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_RECIPIENT_LABELS: dict[rules.Recipient, str] = {
    rules.Recipient.SKATTEETATEN: "Skatteetaten",
    rules.Recipient.BRONNOYSUND: "Brønnøysundregistrene",
    rules.Recipient.ANSATTE: "Ansatte",
}


@dataclass(frozen=True)
class CalendarFeedStatus:
    active: bool
    created_at: datetime | None
    rotated_at: datetime | None


@dataclass(frozen=True)
class IssuedCalendarFeed:
    raw_token: str
    status: CalendarFeedStatus


def _status_from_row(row: CompanyCalendarFeed | None) -> CalendarFeedStatus:
    if row is None:
        return CalendarFeedStatus(active=False, created_at=None, rotated_at=None)
    return CalendarFeedStatus(
        active=True,
        created_at=as_utc(row.created_at),
        rotated_at=as_utc(row.rotated_at) if row.rotated_at is not None else None,
    )


async def get_status(db: AsyncSession, company: Company) -> CalendarFeedStatus:
    """Return whether ``company`` has an active calendar subscription feed."""
    row = await db.scalar(
        select(CompanyCalendarFeed).where(CompanyCalendarFeed.company_id == company.id)
    )
    return _status_from_row(row)


async def create_or_rotate(
    db: AsyncSession, company: Company, *, user_id: int | None
) -> IssuedCalendarFeed:
    """Create a new calendar feed token or rotate the existing one.

    The raw opaque token is returned once; only its SHA-256 digest is stored.
    Rotating immediately invalidates every copy of the previous URL.
    """
    raw_token = f"{TOKEN_PREFIX}{generate_token()}"
    digest = hash_token(raw_token)
    now = utc_now()

    # Serialize concurrent create/rotate/revoke per company so simultaneous
    # first-time creations never raise unhandled IntegrityError on
    # uq_company_calendar_feed_company_id.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    stmt = (
        select(CompanyCalendarFeed)
        .where(CompanyCalendarFeed.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    row = await db.scalar(stmt)
    if row is None:
        new_row = CompanyCalendarFeed(
            company_id=company.id,
            token_hash=digest,
            created_at=now,
            created_by_user_id=user_id,
            rotated_at=None,
        )
        try:
            async with db.begin_nested():
                db.add(new_row)
                await db.flush()
            row = new_row
        except IntegrityError:
            row = await db.scalar(stmt)
            if row is None:
                raise
            row.token_hash = digest
            row.created_by_user_id = user_id
            row.rotated_at = now
            await db.flush()
    else:
        row.token_hash = digest
        row.created_by_user_id = user_id
        row.rotated_at = now
        await db.flush()

    return IssuedCalendarFeed(raw_token=raw_token, status=_status_from_row(row))


async def revoke(db: AsyncSession, company: Company) -> bool:
    """Revoke the company's calendar feed so the URL stops working immediately."""
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    row = await db.scalar(
        select(CompanyCalendarFeed)
        .where(CompanyCalendarFeed.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True


async def resolve_company(db: AsyncSession, raw_token: str) -> Company | None:
    """Resolve an active, non-closed company from a raw calendar feed token."""
    cleaned = raw_token.strip()
    if not cleaned or len(cleaned) > _MAX_TOKEN_LENGTH or not cleaned.startswith(TOKEN_PREFIX):
        return None
    digest = hash_token(cleaned)
    company: Company | None = await db.scalar(
        select(Company)
        .join(CompanyCalendarFeed, CompanyCalendarFeed.company_id == Company.id)
        .where(
            CompanyCalendarFeed.token_hash == digest,
            Company.closed_at.is_(None),
        )
    )
    return company


# --- RFC 5545 iCalendar rendering ---------------------------------------------------


def escape_ics_text(value: str) -> str:
    """Escape text values according to RFC 5545 section 3.3.11."""
    normalised = (
        value.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\u0085", "\n")
        .replace("\u2028", "\n")
        .replace("\u2029", "\n")
    )
    normalised = _ICS_ILLEGAL_CTRL_RE.sub("", normalised)
    return (
        normalised.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def fold_ics_line(line: str) -> str:
    """Fold one iCalendar content line at 75 UTF-8 octets (RFC 5545 section 3.1)."""
    if len(line.encode("utf-8")) <= _MAX_LINE_OCTETS:
        return line

    chunks: list[str] = []
    current: list[str] = []
    current_bytes = 0
    limit = _MAX_LINE_OCTETS

    for ch in line:
        ch_bytes = len(ch.encode("utf-8"))
        if current and current_bytes + ch_bytes > limit:
            chunks.append("".join(current))
            current = [ch]
            current_bytes = ch_bytes
            # Continuation lines begin with a single space octet (CRLF + SP).
            limit = _MAX_LINE_OCTETS - 1
        else:
            current.append(ch)
            current_bytes += ch_bytes

    if current:
        chunks.append("".join(current))
    return "\r\n ".join(chunks)


def _event_uid(company_id: int, frist: service.Frist) -> str:
    parts = [f"myntos-frist-{company_id}", frist.kind.value, str(frist.year)]
    if frist.termin is not None:
        parts.append(f"t{frist.termin}")
    if frist.naering:
        parts.append(frist.naering)
    parts.append(frist.deadline.strftime("%Y%m%d"))
    return "-".join(parts) + "@myntos.no"


def _event_status_text(frist: service.Frist, today_date: date) -> str:
    if frist.done is True:
        return "Levert"
    if frist.is_overdue(today_date):
        return "Forfalt"
    return "Kommende"


def render_ics(
    company: Company,
    found: service.Frister,
    *,
    generated_at: datetime | None = None,
) -> str:
    """Render statutory deadlines for ``company`` as an RFC 5545 VCALENDAR string."""
    stamp = (generated_at or utc_now()).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    cal_name = f"Frister - {company.name}"
    orgnr_part = f" (org.nr. {company.orgnr})" if company.orgnr else ""
    cal_desc = (
        f"Lovpålagte frister for {company.name}{orgnr_part}. "
        "Ingen regnskapstall eller beløp deles i kalenderen."
    )

    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Myntos//Lovpalagte Frister//NB",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_ics_text(cal_name)}",
        f"X-WR-CALDESC:{escape_ics_text(cal_desc)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
        "X-PUBLISHED-TTL:PT12H",
    ]

    for frist in found.frister:
        start_str = frist.deadline.strftime("%Y%m%d")
        end_str = (frist.deadline + timedelta(days=1)).strftime("%Y%m%d")
        recipient = _RECIPIENT_LABELS.get(frist.recipient, frist.recipient.value)
        status_text = _event_status_text(frist, found.today)
        summary = f"{frist.label} ({company.name})"
        description_lines = [
            f"Selskap: {company.name}{orgnr_part}",
            f"Frist: {frist.label}",
            f"Mottaker: {recipient}",
            f"Status: {status_text}",
        ]
        if frist.opprinnelig_frist is not None:
            orig_fmt = frist.opprinnelig_frist.strftime("%d.%m.%Y")
            if frist.flyttet_grunn:
                description_lines.append(
                    f"Ordinær frist: {orig_fmt} ({frist.flyttet_grunn}, flyttet til neste virkedag)"
                )
            else:
                description_lines.append(f"Opprinnelig frist: {orig_fmt}")
        description_lines.append("Se full oversikt og levering i Myntos under Frister.")
        description = "\n".join(description_lines)

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{_event_uid(company.id, frist)}",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{start_str}",
                f"DTEND;VALUE=DATE:{end_str}",
                f"SUMMARY:{escape_ics_text(summary)}",
                f"DESCRIPTION:{escape_ics_text(description)}",
                "CATEGORIES:Frister,Regnskap",
                "TRANSP:TRANSPARENT",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-P7D",
                f"DESCRIPTION:{escape_ics_text(f'Frist om 7 dager: {summary}')}",
                "END:VALARM",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-P1D",
                f"DESCRIPTION:{escape_ics_text(f'Frist i morgen: {summary}')}",
                "END:VALARM",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    return "\r\n".join(fold_ics_line(line) for line in lines) + "\r\n"
