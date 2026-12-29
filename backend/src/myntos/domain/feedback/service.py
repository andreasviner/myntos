"""Sending, reading back, withdrawing and handling feedback.

The sender's half (:func:`submit`, :func:`find`, :func:`withdraw`) is what the
public routes call. There is no public listing of feedback; only the operator
reads submissions, on ``/drift/`` (:mod:`myntos.api.v1.operator`) or through
``python -m myntos.domain.feedback.triage`` on the machine. Replying and
deleting stay on the machine: docs/feedback.md and docs/operator.md say why.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc, utc_now
from myntos.db.session import run_uninterruptible
from myntos.domain.feedback.attachments import delete_screenshot_object
from myntos.domain.feedback.errors import (
    FeedbackBusyError,
    FeedbackInboxFullError,
    FeedbackNotFoundError,
    InvalidFeedbackError,
)
from myntos.domain.feedback.models import (
    AGENT_NAME_LENGTH,
    CLOSED_STATUSES,
    CONTACT_EMAIL_LENGTH,
    PAGE_LENGTH,
    Feedback,
    FeedbackKind,
    FeedbackSource,
    FeedbackStatus,
)

if TYPE_CHECKING:
    from myntos.storage.base import DocumentStorage

# Short enough to say something («Knappen Lagre gjør ingenting»), long enough
# that a stray click on «Send» with an empty box is refused rather than read.
TEXT_MIN_LENGTH = 10
# A long bug report with steps is a couple of thousand characters. Twice that
# is somebody pasting a document, which is usually somebody's books.
TEXT_MAX_LENGTH = 5000

# 120 bits, as 20 URL-safe characters: unguessable, and short enough to read
# out of a link. Not prefixed like the key credentials (myntos_ck_ and so on),
# because it opens nothing but the one item it was made for.
_REFERENCE_BYTES = 15

_WINDOW = timedelta(hours=1)
_MAX_PG_INT32 = 2_147_483_647

# Every C0 control except tab and newline, DEL, C1 controls (0x80-0x9f, which
# include 8-bit CSI 0x9b), and Unicode bidirectional overrides/isolates/marks
# (SEC-42). The operator reads feedback in a terminal.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_BLANK_LINES = re.compile(r"\n{3,}")
_WHITESPACE = re.compile(r"\s+")
_EMAIL_ADAPTER: TypeAdapter[EmailStr] = TypeAdapter(EmailStr)

# Monotonic process-level anti-abuse trackers that survive POST+DELETE cycling
# (SEC-29). No sender identity or IP is stored: only submission timestamps.
_rate_lock = threading.Lock()
_recent_submissions: deque[datetime] = deque()
_recent_screenshot_uploads: deque[datetime] = deque()
_last_notice_sent_at: datetime | None = None
_MAX_TRACKED_SUBMISSIONS = 4096


def forget_rate_limits() -> None:
    """Reset process-level feedback submission & notification throttles (tests)."""
    global _last_notice_sent_at
    with _rate_lock:
        _recent_submissions.clear()
        _recent_screenshot_uploads.clear()
        _last_notice_sent_at = None


def check_screenshot_upload_rate_limit(*, max_per_hour: int, now: datetime | None = None) -> None:
    """Enforce a zero-IP rolling-hour cap on anonymous screenshot uploads/replacements."""
    if max_per_hour <= 0:
        raise FeedbackBusyError("For mange skjermbilder den siste timen. Vent litt og prøv igjen.")
    moment = as_utc(now) if now is not None else utc_now()
    cutoff = moment - _WINDOW
    with _rate_lock:
        while _recent_screenshot_uploads and _recent_screenshot_uploads[0] <= cutoff:
            _recent_screenshot_uploads.popleft()
        if len(_recent_screenshot_uploads) >= max_per_hour:
            raise FeedbackBusyError(
                "For mange skjermbilder den siste timen. Vent litt og prøv igjen."
            )
        if len(_recent_screenshot_uploads) >= _MAX_TRACKED_SUBMISSIONS:
            _recent_screenshot_uploads.popleft()
        _recent_screenshot_uploads.append(moment)


def strip_terminal_controls(value: str) -> str:
    """Remove C0/C1 control characters and Unicode bidi overrides for safe display (SEC-42)."""
    return _CONTROL.sub("", value)


def _recent_memory_count(now: datetime) -> int:
    moment = as_utc(now)
    cutoff = moment - _WINDOW
    with _rate_lock:
        while _recent_submissions and _recent_submissions[0] <= cutoff:
            _recent_submissions.popleft()
        return sum(1 for ts in _recent_submissions if cutoff < ts <= moment)


def _record_submission(now: datetime) -> None:
    moment = as_utc(now)
    cutoff = moment - _WINDOW
    with _rate_lock:
        while _recent_submissions and _recent_submissions[0] <= cutoff:
            _recent_submissions.popleft()
        if len(_recent_submissions) >= _MAX_TRACKED_SUBMISSIONS:
            _recent_submissions.popleft()
        _recent_submissions.append(moment)


def claim_notice_slot(*, now: datetime | None = None) -> bool:
    """Return True at most once per quiet hour, unaffected by feedback withdrawals (SEC-29)."""
    global _last_notice_sent_at
    ts = as_utc(now) if now is not None else utc_now()
    with _rate_lock:
        if _last_notice_sent_at is not None and ts - _last_notice_sent_at < _WINDOW:
            return False
        _last_notice_sent_at = ts
        return True


@dataclass(frozen=True)
class Submission:
    """What a sender sends, before anything is checked."""

    kind: FeedbackKind
    text: str
    page: str | None = None
    source: FeedbackSource = FeedbackSource.PERSON
    agent_name: str | None = None
    contact_email: str | None = None


def hash_reference(reference: str) -> str:
    return hashlib.sha256(reference.encode("utf-8")).hexdigest()


def _clean_text(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    return _BLANK_LINES.sub("\n\n", text).strip()


def _clean_line(value: str | None, *, label: str, limit: int) -> str | None:
    """One line of something, or ``None``; never a second message hidden in a field."""
    if value is None:
        return None
    line = _WHITESPACE.sub(" ", _CONTROL.sub("", value)).strip()
    if not line:
        return None
    if len(line) > limit:
        raise InvalidFeedbackError(f"{label} kan være høyst {limit} tegn.")
    return line


def _clean_contact_email(value: str | None) -> str | None:
    """Validate an optional contact e-mail address, returning ``None`` when blank.

    Validated in the domain with Pydantic's ``EmailStr`` adapter rather than on
    the request schema so malformed input fails with ``invalid_feedback`` and a
    clear bokmål message, matching the other feedback fields.
    """
    if value is None:
        return None
    cleaned = _CONTROL.sub("", value).strip()
    if not cleaned:
        return None
    if len(cleaned) > CONTACT_EMAIL_LENGTH:
        raise InvalidFeedbackError(f"E-postadressen kan være høyst {CONTACT_EMAIL_LENGTH} tegn.")
    try:
        validated = str(_EMAIL_ADAPTER.validate_python(cleaned))
    except ValidationError as error:
        raise InvalidFeedbackError(
            "Skriv en gyldig e-postadresse, eller la feltet stå tomt."
        ) from error
    if len(validated) > CONTACT_EMAIL_LENGTH:
        raise InvalidFeedbackError(f"E-postadressen kan være høyst {CONTACT_EMAIL_LENGTH} tegn.")
    return validated


def _checked(submission: Submission) -> tuple[str, str | None, str | None, str | None]:
    text = _clean_text(submission.text)
    if len(text) < TEXT_MIN_LENGTH:
        raise InvalidFeedbackError(
            f"Skriv litt mer, minst {TEXT_MIN_LENGTH} tegn, så vi forstår hva det gjelder."
        )
    if len(text) > TEXT_MAX_LENGTH:
        raise InvalidFeedbackError(
            f"Teksten kan være høyst {TEXT_MAX_LENGTH} tegn. Del det opp, eller skriv det "
            "viktigste først."
        )
    page = _clean_line(submission.page, label="Siden", limit=PAGE_LENGTH)
    agent_name = _clean_line(
        submission.agent_name, label="Navnet på agenten", limit=AGENT_NAME_LENGTH
    )
    contact_email = _clean_contact_email(submission.contact_email)
    if submission.source is FeedbackSource.PERSON:
        # A name for a program, on something a person sent, would be a field
        # nobody can explain later. Dropped rather than refused: the person
        # did nothing wrong, the client did.
        agent_name = None
    return text, page, agent_name, contact_email


async def _count(db: AsyncSession, *conditions: ColumnElement[bool]) -> int:
    count = await db.scalar(select(func.count()).select_from(Feedback).where(*conditions))
    return int(count or 0)


async def submit(
    db: AsyncSession,
    submission: Submission,
    *,
    max_per_hour: int,
    max_unread: int,
    now: datetime | None = None,
) -> tuple[Feedback, str]:
    """Store one piece of feedback and return it with its reference.

    The reference is returned here and nowhere else, ever: only its digest is
    stored. Refused with :class:`FeedbackBusyError` when the hour's cap or the
    cap on unread items is reached, which is about everybody's feedback
    together and never about this sender (docs/feedback.md, the cap).
    """
    text, page, agent_name, contact_email = _checked(submission)
    now = as_utc(now) if now is not None else utc_now()
    db_hour_count = await _count(db, Feedback.created_at > now - _WINDOW)
    if max(db_hour_count, _recent_memory_count(now)) >= max_per_hour:
        raise FeedbackBusyError(
            "Det har kommet mange tilbakemeldinger den siste timen. Prøv igjen om en time."
        )
    if await _count(db, Feedback.status == FeedbackStatus.NEW) >= max_unread:
        raise FeedbackInboxFullError(
            "Vi har mange tilbakemeldinger vi ikke har lest ennå, og tar ikke imot flere før vi "
            "har det. Prøv igjen om noen dager, eller skriv til kontakt@myntos.no."
        )
    reference = secrets.token_urlsafe(_REFERENCE_BYTES)
    item = Feedback(
        reference_hash=hash_reference(reference),
        kind=submission.kind,
        source=submission.source,
        agent_name=agent_name,
        text=text,
        page=page,
        contact_email=contact_email,
        status=FeedbackStatus.NEW,
        created_at=now,
    )
    db.add(item)
    await db.flush()
    _record_submission(now)
    return item, reference


async def find(db: AsyncSession, reference: str) -> Feedback:
    """The item ``reference`` was made for, or :class:`FeedbackNotFoundError`."""
    cleaned = reference.strip()
    if len(cleaned) < 8 or len(cleaned) > 64:
        raise FeedbackNotFoundError(
            "Finner ingen tilbakemelding med den referansen. Den kan være trukket tilbake, "
            "eller slettet etter at den var ferdig behandlet."
        )
    item = await db.scalar(
        select(Feedback).where(Feedback.reference_hash == hash_reference(cleaned))
    )
    if item is None:
        raise FeedbackNotFoundError(
            "Finner ingen tilbakemelding med den referansen. Den kan være trukket tilbake, "
            "eller slettet etter at den var ferdig behandlet."
        )
    return item


async def withdraw(
    db: AsyncSession,
    reference: str,
    *,
    storage: DocumentStorage | None = None,
) -> None:
    """Delete what the holder of ``reference`` sent, including any screenshot.

    The only way a sender can take back what they wrote, and therefore the
    whole of their right to erasure: nothing else ties the row to them.
    """
    cleaned = reference.strip()
    if not (8 <= len(cleaned) <= 64):
        raise FeedbackNotFoundError(
            "Finner ingen tilbakemelding med den referansen. Den kan være trukket tilbake, "
            "eller slettet etter at den var ferdig behandlet."
        )
    # Lock the feedback row so a concurrent PUT .../skjermbilde cannot commit
    # a new screenshot object after we snapshot ``screenshot_storage_key``.
    item = await db.scalar(
        select(Feedback)
        .where(Feedback.reference_hash == hash_reference(cleaned))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if item is None:
        raise FeedbackNotFoundError(
            "Finner ingen tilbakemelding med den referansen. Den kan være trukket tilbake, "
            "eller slettet etter at den var ferdig behandlet."
        )
    screenshot_key = item.screenshot_storage_key
    await db.delete(item)
    await db.commit()
    if screenshot_key and storage is not None:
        await run_uninterruptible(delete_screenshot_object(storage, screenshot_key))


async def arrived_since(db: AsyncSession, since: datetime, *, before_id: int) -> int:
    """How many items came in after ``since``, not counting ``before_id`` and later.

    For the operator's notice: one mail for the first item after a quiet
    hour, not one per item in a burst.
    """
    return await _count(db, Feedback.created_at > since, Feedback.id < before_id)


async def unread_count(db: AsyncSession) -> int:
    return await _count(db, Feedback.status == FeedbackStatus.NEW)


# --- The operator's half ------------------------------------------------------------


async def for_operator(
    db: AsyncSession,
    *,
    status: FeedbackStatus | None = None,
    limit: int = 100,
    newest_first: bool = False,
) -> list[Feedback]:
    """Items to read, oldest first by default: the order a queue is worked in.

    The page asks for the newest first instead, because it is read top down
    and what arrived since the last visit belongs at the top.
    """
    if newest_first:
        query = select(Feedback).order_by(Feedback.created_at.desc(), Feedback.id.desc())
    else:
        query = select(Feedback).order_by(Feedback.created_at, Feedback.id)
    query = query.limit(limit)
    if status is not None:
        query = query.where(Feedback.status == status)
    return list(await db.scalars(query))


async def get(db: AsyncSession, item_id: int, *, for_update: bool = False) -> Feedback:
    if item_id < 1 or item_id > _MAX_PG_INT32:
        raise FeedbackNotFoundError(f"Ingen tilbakemelding har nummer {item_id}.")
    # A select rather than db.get: docs/company-isolation.md counts the
    # db.get calls in the backend, and this one is not company-scoped either
    # way, since only the operator (on the machine, or with the operator key)
    # ever names an item by id.
    stmt = select(Feedback).where(Feedback.id == item_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    item = await db.scalar(stmt)
    if item is None:
        raise FeedbackNotFoundError(f"Ingen tilbakemelding har nummer {item_id}.")
    return item


def set_status(item: Feedback, status: FeedbackStatus, *, now: datetime | None = None) -> None:
    ts = as_utc(now) if now is not None else utc_now()
    item.status = status
    item.changed_at = ts
    if status is FeedbackStatus.DONE:
        if item.resolved_at is None:
            item.resolved_at = ts
    else:
        item.resolved_at = None


def set_reply(item: Feedback, reply: str | None, *, now: datetime | None = None) -> None:
    """The operator's answer, which the sender reads with their reference.

    Setting it marks a new item read: an item somebody has answered has been
    read, and leaving it ``new`` would keep it in the unread cap.
    """
    cleaned = _clean_text(reply) if reply is not None else ""
    item.reply = cleaned or None
    if item.status is FeedbackStatus.NEW:
        item.status = FeedbackStatus.READ
    item.changed_at = as_utc(now) if now is not None else utc_now()


def clean_operator_mail_message(value: str) -> str:
    """Clean and validate an operator's one-off thank-you or follow-up e-mail text.

    Used by ``POST /api/v1/drift/tilbakemeldinger/{number}/epost`` when mailing
    a feedback sender directly without storing the message on the row.
    """
    cleaned = _clean_text(value)
    if not cleaned:
        raise InvalidFeedbackError("Skriv en melding før du sender e-post.")
    if len(cleaned) > TEXT_MAX_LENGTH:
        raise InvalidFeedbackError(f"Meldingen kan være høyst {TEXT_MAX_LENGTH} tegn.")
    return cleaned


async def purge_closed(
    db: AsyncSession,
    *,
    retention_days: int,
    storage: DocumentStorage | Callable[[], DocumentStorage] | None = None,
    now: datetime | None = None,
) -> int:
    """Delete items that ended (done or declined) more than ``retention_days`` ago.

    An item still open is kept however old, because somebody is still waiting
    for it. Also removes any attached screenshots from document storage (calling
    a lazy storage factory only when at least one expired row actually carries a
    screenshot key). The count is returned for the log line.
    """
    cutoff = (as_utc(now) if now is not None else utc_now()) - timedelta(days=retention_days)
    where_clause = (
        Feedback.status.in_(CLOSED_STATUSES),
        func.coalesce(Feedback.changed_at, Feedback.created_at) < cutoff,
    )
    returned_keys = list(
        await db.scalars(
            delete(Feedback).where(*where_clause).returning(Feedback.screenshot_storage_key)
        )
    )
    count = len(returned_keys)
    screenshot_keys = [key for key in returned_keys if key]
    if screenshot_keys and storage is not None:
        from myntos.domain.identity import pitr_ledger

        resolved_storage = storage() if callable(storage) else storage
        keys_to_delete = tuple(screenshot_keys)

        async def _delete_purged_screenshots() -> None:
            for key in keys_to_delete:
                await delete_screenshot_object(resolved_storage, key)

        pitr_ledger.schedule_post_commit(db, _delete_purged_screenshots)
    return count
