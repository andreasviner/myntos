"""Pure scheduling rules for statutory legal-document push notifications.

Every deliverable legal document in Myntos (MVA-melding, A-melding,
Aksjonærregisteroppgave, Skattemelding, and Årsregnskap) follows the same
four-stage reminder cadence in Norwegian local time (``Europe/Oslo``), and
every stage is suppressed as soon as Myntos knows the filing is delivered
(``frist.done is True``):

1. **``deliverable``** - 24 hours after the document first becomes deliverable
   (period end + 1 day, or payroll posting for A-melding, or financial-year
   close for Årsregnskap), nudged out of overnight quiet hours (21:00-08:00)
   to 09:00 Oslo so notifications never wake people at midnight.
2. **``reminder_7d``** - 7 days before the statutory deadline at 09:00 Oslo.
3. **``reminder_24h``** - the evening before the deadline (18:00 Oslo on
   ``deadline - 1 day``), marked **Time-Sensitive** on iOS. Placing it at 18:00
   the evening before rather than 00:00 midnight ensures a Time-Sensitive alert
   never breaks through Sleep Focus in the middle of the night while still
   giving a full business day to submit.
4. **``reminder_6h``** - 6 hours before the 23:59:59 Oslo filing cutoff
   (18:00 Oslo on ``deadline``), marked **Time-Sensitive** on iOS.

Payloads carry zero accounting figures or PII (only the generic filing label
and deadline date) because push messages traverse non-EEA transport relays.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from myntos.core.clock import as_utc
from myntos.core.i18n import normalize_language
from myntos.domain.frister.rules import Kind
from myntos.domain.frister.service import Frist
from myntos.domain.mva.periods import PeriodType, Termin, UnknownPeriodError
from myntos.domain.notifications.models import NotificationCategory
from myntos.domain.notifications.transport import PushPayload, brand_display_name

OSLO_TZ = ZoneInfo("Europe/Oslo")

#: Statutory filings that can be delivered and whose filed status Myntos tracks.
DELIVERABLE_KINDS: frozenset[Kind] = frozenset(
    {
        Kind.MVA_MELDING,
        Kind.A_MELDING,
        Kind.AKSJONAERREGISTEROPPGAVE,
        Kind.SKATTEMELDING,
        Kind.ARSREGNSKAP,
    }
)

#: All statutory deadlines eligible for proactive push and email reminders.
#: ``FORSKUDDSSKATT`` is a payment deadline (no ``deliverable`` stage; only
#: ``reminder_7d``, ``reminder_24h``, and ``reminder_6h``) and is suppressed
#: whenever a posted non-reversed advance-tax payment marks ``frist.done=True``.
REMINDER_KINDS: frozenset[Kind] = DELIVERABLE_KINDS | frozenset({Kind.FORSKUDDSSKATT})

_FORSKUDD_TERMIN_RE = re.compile(r"(\d+)\.\s*termin", re.IGNORECASE)

_MORNING_HOUR = 9
_EVENING_HOUR = 18
_QUIET_START_HOUR = 21
_QUIET_END_HOUR = 8
_DELIVERABLE_CATCHUP_WINDOW = timedelta(hours=48)
_REMINDER_7D_CATCHUP_WINDOW = timedelta(hours=24)


class DeadlineStage(enum.StrEnum):
    DELIVERABLE = "deliverable"
    REMINDER_7D = "reminder_7d"
    REMINDER_24H = "reminder_24h"
    REMINDER_6H = "reminder_6h"


@dataclass(frozen=True)
class CompanyDeadlineContext:
    """Supplemental company facts used to compute exact ``first_deliverable_at``."""

    company_id: int
    wound_up_on: date | None
    #: Maps MVA ``naering`` key (``None`` for single-return companies) to its period type.
    mva_period_types: dict[str | None, PeriodType]
    #: Maps financial year integer to its ``closed_at`` timestamp (if closed).
    year_closed_at: dict[int, datetime]
    #: Maps ``(year, month)`` to earliest ``posted_at`` among posted payroll runs.
    payroll_posted_at: dict[tuple[int, int], datetime]


@dataclass(frozen=True)
class DueDeadlineNotification:
    """One legal-document reminder that is currently inside its send window."""

    company_id: int
    frist: Frist
    stage: DeadlineStage
    event_key: str
    time_sensitive: bool
    route: str


def as_oslo(dt: datetime) -> datetime:
    """Convert ``dt`` (treating naive datetimes as UTC) to ``Europe/Oslo``."""
    return as_utc(dt).astimezone(OSLO_TZ)


def _nudge_to_civil_hours(dt_oslo: datetime) -> datetime:
    """Keep non-urgent notifications out of overnight quiet hours (21:00-08:00 Oslo)."""
    if dt_oslo.hour >= _QUIET_START_HOUR:
        next_day = dt_oslo.date() + timedelta(days=1)
        return datetime.combine(next_day, time(_MORNING_HOUR, 0), tzinfo=OSLO_TZ)
    if dt_oslo.hour < _QUIET_END_HOUR:
        return datetime.combine(dt_oslo.date(), time(_MORNING_HOUR, 0), tzinfo=OSLO_TZ)
    return dt_oslo


def first_deliverable_at(frist: Frist, ctx: CompanyDeadlineContext) -> datetime | None:
    """Return the timestamp in ``Europe/Oslo`` when ``frist`` first became deliverable.

    Returns ``None`` when the document cannot yet be delivered (for instance, an
    Årsregnskap whose financial year has not been closed yet).
    """
    if frist.kind is Kind.MVA_MELDING:
        if frist.termin is None:
            return None
        period_type = ctx.mva_period_types.get(frist.naering) or ctx.mva_period_types.get(None)
        if period_type is None:
            return None
        try:
            termin = Termin(period_type, frist.year, frist.termin)
        except UnknownPeriodError:
            return None
        # MVA becomes deliverable the day after ``termin.end`` (domain/mva/service.py:is_past).
        return datetime.combine(termin.end + timedelta(days=1), time(0, 0), tzinfo=OSLO_TZ)

    if frist.kind is Kind.A_MELDING:
        if frist.termin is None or not 1 <= frist.termin <= 12:
            return None
        posted_at = ctx.payroll_posted_at.get((frist.year, frist.termin))
        if posted_at is not None:
            return as_oslo(posted_at)
        # No posted payroll run yet: month becomes complete on the 1st of the next month.
        next_year, next_month = (
            (frist.year + 1, 1) if frist.termin == 12 else (frist.year, frist.termin + 1)
        )
        return datetime(next_year, next_month, 1, 0, 0, tzinfo=OSLO_TZ)

    if frist.kind is Kind.AKSJONAERREGISTEROPPGAVE:
        return datetime(frist.year + 1, 1, 1, 0, 0, tzinfo=OSLO_TZ)

    if frist.kind is Kind.SKATTEMELDING:
        last = (
            ctx.wound_up_on
            if ctx.wound_up_on is not None and ctx.wound_up_on.year == frist.year
            else date(frist.year, 12, 31)
        )
        return datetime.combine(last + timedelta(days=1), time(0, 0), tzinfo=OSLO_TZ)

    if frist.kind is Kind.ARSREGNSKAP:
        # Regnskapsregisteret and Myntos both require the financial year to be
        # closed (``aar_ikke_avsluttet``) before Årsregnskap can be filed.
        closed_at = ctx.year_closed_at.get(frist.year)
        if closed_at is None:
            return None
        year_end_open = datetime(frist.year + 1, 1, 1, 0, 0, tzinfo=OSLO_TZ)
        closed_oslo = as_oslo(closed_at)
        return max(year_end_open, closed_oslo)

    return None


def route_for_kind(kind: Kind) -> str:
    """Return the in-app mobile route that opens this statutory filing screen."""
    if kind is Kind.MVA_MELDING:
        return "/frister/mva"
    if kind is Kind.A_MELDING:
        return "/frister/amelding"
    if kind is Kind.AKSJONAERREGISTEROPPGAVE:
        return "/frister/aksjonaer"
    if kind is Kind.SKATTEMELDING:
        return "/frister/skattemelding"
    if kind is Kind.ARSREGNSKAP:
        return "/frister/aarsregnskap"
    return "/frister"


def _resolved_termin_key(frist: Frist) -> str:
    if frist.termin is not None:
        return str(frist.termin)
    if frist.kind is Kind.FORSKUDDSSKATT:
        match = _FORSKUDD_TERMIN_RE.search(frist.label)
        if match is not None:
            return match.group(1)
        return frist.deadline.isoformat()
    return "0"


def deadline_event_key(company_id: int, frist: Frist, stage: DeadlineStage) -> str:
    """Return a stable per-company, per-filing, per-stage key for deduplication."""
    termin_part = _resolved_termin_key(frist)
    naering_part = frist.naering or "default"
    return (
        f"frist:{company_id}:{frist.kind.value}:{frist.year}:"
        f"{termin_part}:{naering_part}:{stage.value}"
    )


def evaluate_due_for_frist(
    frist: Frist,
    ctx: CompanyDeadlineContext,
    *,
    now: datetime,
) -> list[DueDeadlineNotification]:
    """Return the stage(s) currently due to fire for one ``Frist`` at ``now``.

    Never emits anything when ``frist.done is True`` (already delivered/paid) or
    when the deadline day has already passed in ``Europe/Oslo``.
    """
    if frist.kind not in REMINDER_KINDS:
        return []
    if frist.done is True:
        return []

    now_oslo = as_oslo(now)
    # Statutory Norwegian filing deadlines expire at 23:59:59 Oslo on ``frist.deadline``.
    deadline_cutoff = datetime.combine(
        frist.deadline + timedelta(days=1), time(0, 0), tzinfo=OSLO_TZ
    )
    if now_oslo >= deadline_cutoff:
        return []

    reminder_6h_at = deadline_cutoff - timedelta(hours=6)  # 18:00 Oslo on deadline day
    reminder_24h_at = datetime.combine(
        frist.deadline - timedelta(days=1), time(_EVENING_HOUR, 0), tzinfo=OSLO_TZ
    )
    reminder_7d_at = datetime.combine(
        frist.deadline - timedelta(days=7), time(_MORNING_HOUR, 0), tzinfo=OSLO_TZ
    )

    route = route_for_kind(frist.kind)
    due: list[DueDeadlineNotification] = []

    # 1. Deliverable: 24 hours after first possible delivery time (civil hours).
    earliest = first_deliverable_at(frist, ctx)
    if earliest is not None:
        deliverable_at = _nudge_to_civil_hours(earliest + timedelta(hours=24))
        deliverable_end = min(deliverable_at + _DELIVERABLE_CATCHUP_WINDOW, reminder_24h_at)
        if deliverable_at <= now_oslo < deliverable_end:
            due.append(
                DueDeadlineNotification(
                    company_id=ctx.company_id,
                    frist=frist,
                    stage=DeadlineStage.DELIVERABLE,
                    event_key=deadline_event_key(ctx.company_id, frist, DeadlineStage.DELIVERABLE),
                    time_sensitive=False,
                    route=route,
                )
            )

    # 2. 7 days before deadline (24h catch-up window so copy stays truthful).
    reminder_7d_end = min(reminder_7d_at + _REMINDER_7D_CATCHUP_WINDOW, reminder_24h_at)
    if reminder_7d_at <= now_oslo < reminder_7d_end:
        due.append(
            DueDeadlineNotification(
                company_id=ctx.company_id,
                frist=frist,
                stage=DeadlineStage.REMINDER_7D,
                event_key=deadline_event_key(ctx.company_id, frist, DeadlineStage.REMINDER_7D),
                time_sensitive=False,
                route=route,
            )
        )

    # 3. 24 hours before (evening before deadline until 6h mark); Time-Sensitive on iOS.
    if reminder_24h_at <= now_oslo < reminder_6h_at:
        due.append(
            DueDeadlineNotification(
                company_id=ctx.company_id,
                frist=frist,
                stage=DeadlineStage.REMINDER_24H,
                event_key=deadline_event_key(ctx.company_id, frist, DeadlineStage.REMINDER_24H),
                time_sensitive=True,
                route=route,
            )
        )

    # 4. 6 hours before deadline cutoff (18:00-23:59 Oslo on deadline day) - Time-Sensitive on iOS.
    if reminder_6h_at <= now_oslo < deadline_cutoff:
        due.append(
            DueDeadlineNotification(
                company_id=ctx.company_id,
                frist=frist,
                stage=DeadlineStage.REMINDER_6H,
                event_key=deadline_event_key(ctx.company_id, frist, DeadlineStage.REMINDER_6H),
                time_sensitive=True,
                route=route,
            )
        )

    return due


_EN_KIND_LABELS: dict[Kind, str] = {
    Kind.MVA_MELDING: "VAT return (MVA-melding)",
    Kind.A_MELDING: "A-melding",
    Kind.AKSJONAERREGISTEROPPGAVE: "Shareholder register return (RF-1086)",
    Kind.SKATTEMELDING: "Tax return (Skattemelding)",
    Kind.ARSREGNSKAP: "Annual accounts (Årsregnskap)",
    Kind.FORSKUDDSSKATT: "Advance tax (Forskuddsskatt)",
}


def display_label(frist: Frist, lang: str) -> str:
    """Localized statutory deadline label shared across push and email reminders."""
    if lang == "en":
        base = _EN_KIND_LABELS.get(frist.kind, frist.label)
        if frist.kind is Kind.A_MELDING and frist.termin is not None:
            return f"{base} {frist.year}-{frist.termin:02d}"
        if frist.kind is Kind.MVA_MELDING and frist.termin is not None:
            return f"{base} term {frist.termin} ({frist.year})"
        if frist.kind is Kind.FORSKUDDSSKATT:
            termin_no = frist.termin
            if termin_no is None:
                match = _FORSKUDD_TERMIN_RE.search(frist.label)
                if match is not None:
                    termin_no = int(match.group(1))
            if termin_no is not None:
                return f"{base} term {termin_no} ({frist.year})"
        return f"{base} ({frist.year})"
    return frist.label


def build_deadline_payload(
    item: DueDeadlineNotification,
    *,
    language: str,
    now: datetime,
    allow_time_sensitive: bool,
) -> PushPayload:
    """Render a localized, zero-PII push notification for ``item``."""
    lang = normalize_language(language)
    now_oslo = as_oslo(now)
    brand = brand_display_name()
    label = display_label(item.frist, lang)
    deadline_nb = item.frist.deadline.strftime("%d.%m.%Y")
    deadline_en = item.frist.deadline.isoformat()
    is_urgent = item.time_sensitive and allow_time_sensitive
    channel_id = "urgent_deadlines" if item.time_sensitive else "deadlines"
    is_payment = item.frist.kind is Kind.FORSKUDDSSKATT

    if lang == "en":
        if is_payment:
            if item.stage is DeadlineStage.REMINDER_7D:
                title = f"7 days left: {label}"
                body = (
                    f"Payment deadline for {label} is {deadline_en}. "
                    "Check whether advance tax is due."
                )
            elif item.stage is DeadlineStage.REMINDER_24H:
                if now_oslo.date() >= item.frist.deadline:
                    title = f"Due today: {label}"
                    body = f"Payment deadline for {label} is today ({deadline_en})."
                else:
                    title = f"Due tomorrow: {label}"
                    body = f"Payment deadline for {label} is tomorrow ({deadline_en})."
            else:
                title = f"6 hours left: {label}"
                body = f"Urgent: Payment deadline for {label} is tonight ({deadline_en})."
        elif item.stage is DeadlineStage.DELIVERABLE:
            title = f"Ready to submit: {label}"
            body = f"You can now submit {label} in {brand}. Statutory deadline: {deadline_en}."
        elif item.stage is DeadlineStage.REMINDER_7D:
            title = f"7 days left: {label}"
            body = f"{label} has not been submitted yet. Deadline is {deadline_en}."
        elif item.stage is DeadlineStage.REMINDER_24H:
            if now_oslo.date() >= item.frist.deadline:
                title = f"Due today: {label}"
                body = f"{label} must be submitted today ({deadline_en}) before 23:59."
            else:
                title = f"Due tomorrow: {label}"
                body = f"{label} must be submitted by tomorrow ({deadline_en}) at 23:59."
        else:
            title = f"6 hours left: {label}"
            body = f"Urgent: {label} has not been submitted yet. Deadline is tonight at 23:59."
    elif is_payment:
        if item.stage is DeadlineStage.REMINDER_7D:
            title = f"7 dager til frist: {label}"
            body = (
                f"Betalingsfrist for {label} er {deadline_nb}. "
                "Sjekk om selskapet har forskuddsskatt å betale."
            )
        elif item.stage is DeadlineStage.REMINDER_24H:
            if now_oslo.date() >= item.frist.deadline:
                title = f"Frist i dag: {label}"
                body = f"Betalingsfristen for {label} er i dag ({deadline_nb})."
            else:
                title = f"Frist i morgen: {label}"
                body = f"Betalingsfristen for {label} er i morgen ({deadline_nb})."
        else:
            title = f"6 timer til frist: {label}"
            body = f"Haster: Betalingsfristen for {label} utløper i kveld ({deadline_nb})."
    elif item.stage is DeadlineStage.DELIVERABLE:
        title = f"Klar til levering: {label}"
        body = f"Du kan nå levere {label} i {brand}. Fristen er {deadline_nb}."
    elif item.stage is DeadlineStage.REMINDER_7D:
        title = f"7 dager til frist: {label}"
        body = f"{label} er ikke levert ennå. Fristen er {deadline_nb}."
    elif item.stage is DeadlineStage.REMINDER_24H:
        if now_oslo.date() >= item.frist.deadline:
            title = f"Frist i dag: {label}"
            body = f"{label} er ikke levert ennå. Fristen utløper i dag ({deadline_nb}) kl. 23:59."
        else:
            title = f"Frist i morgen: {label}"
            body = (
                f"{label} er ikke levert ennå. Fristen utløper i morgen ({deadline_nb}) kl. 23:59."
            )
    else:
        title = f"6 timer til frist: {label}"
        body = f"Haster: {label} er ikke levert ennå. Fristen utløper i kveld kl. 23:59."

    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.DEADLINES.value,
        event_type=f"deadline_{item.stage.value}",
        channel_id=channel_id,
        time_sensitive=is_urgent,
        data={
            "type": f"deadline_{item.stage.value}",
            "company_id": item.company_id,
            "route": item.route,
            "kind": item.frist.kind.value,
            "year": item.frist.year,
        },
    )
