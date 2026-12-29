"""Bug reports, improvements and wishes from anybody, anonymous by default.

Five routes, all public, and none of them asks who is calling: there is no
``CurrentUser``, ``CurrentCaller`` or ``CurrentCompany`` anywhere in this
file, and that is the whole of how a signed-in person stays anonymous here.
Their browser sends the session cookie with the request like any other, and
nothing reads it; an agent's bearer token is not looked at either. The table
has no column that could hold either (``myntos.domain.feedback.models``).

There is no public list of feedback: only the operator reads submissions on
``/drift/`` (and in ``triage``), and only the holder of the secret reference
can read or withdraw their own item.

The request itself would still name the sender in one place: uvicorn's access
log, which records the client's address for every request because Caddy
forwards it. :func:`keep_out_of_the_access_log` drops those lines for these
routes, and ``create_app`` installs it. See docs/feedback.md.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, BackgroundTasks, File, Path, Response, UploadFile, status
from pydantic import BaseModel, Field

from myntos.api.deps import NO_KEY_NEEDED, DbSession, OutgoingMail, Storage
from myntos.api.files import file_response, read_upload_capped
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.mail import Mailer
from myntos.db.session import release_db_before_io
from myntos.domain.feedback import attachments, service
from myntos.domain.feedback.errors import InvalidFeedbackError
from myntos.domain.feedback.mail import feedback_notice
from myntos.domain.feedback.models import (
    AGENT_NAME_LENGTH,
    CONTACT_EMAIL_LENGTH,
    PAGE_LENGTH,
    Feedback,
    FeedbackKind,
    FeedbackSource,
    FeedbackStatus,
)

logger = logging.getLogger(__name__)

PATH = "/tilbakemeldinger"
_FULL_PATH = f"/api/v1{PATH}"
_MULTI_SLASH_RE = re.compile(r"/+")

router = APIRouter(prefix=PATH, tags=["tilbakemelding"])

# A reference is 20 characters; lengths outside [8, 64] are refused as 404
# feedback_not_found in domain/feedback/service.py rather than FastAPI 422 so
# truncated/corrupted #ref= URLs show a clean localized message without logging
# an ERROR on /drift/.
Reference = Annotated[str, Path(max_length=256)]


class _NotTheFeedbackRoutes(logging.Filter):
    """Drops uvicorn's access-log line for a request to these routes.

    uvicorn logs ``'%s - "%s %s HTTP/%s" %d'`` with the client address first
    and the path third. Behind Caddy that address is the sender's own, from
    ``X-Forwarded-For``, and the journal keeps it beside the path. For every
    other route that is the incident log the personvernerklæring describes;
    for these it would be the one record of who sent what.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            # uvicorn logs ``scope["raw_path"]`` (not percent-decoded) while
            # routing on ``unquote(raw_path)``. Decode the path component first
            # so requests like ``/api/v1/%74ilbakemeldinger`` or
            # ``/api/v1/tilbakemeldinger%2F<ref>`` never bypass suppression and
            # leak the sender's IP or secret reference into the access log.
            raw_path = args[2].split("?", 1)[0]
            normalized = _MULTI_SLASH_RE.sub("/", unquote(raw_path))
            return not (
                normalized == _FULL_PATH
                or normalized.startswith((f"{_FULL_PATH}/", f"{_FULL_PATH}?"))
            )
        return True


def keep_out_of_the_access_log() -> None:
    """Install the filter above on uvicorn's access logger, once.

    Called from ``create_app``, which uvicorn runs after it has configured its
    logging, so the filter is not replaced. Configuring logging again does not
    clear a logger's filters, only its handlers.
    """
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(existing, _NotTheFeedbackRoutes) for existing in access.filters):
        access.addFilter(_NotTheFeedbackRoutes())


class FeedbackRequest(BaseModel):
    kind: FeedbackKind = Field(
        description="What it is: bug (something does not work as it says), improvement "
        "(something works but could be better) or request (something Myntos does not do)."
    )
    # A hard ceiling well above the real one, so an absurd body is refused by
    # the parser; the real limit, with its bokmål message, is the domain's.
    text: str = Field(
        max_length=4 * service.TEXT_MAX_LENGTH,
        description=f"What happened or what is wanted, in any language. "
        f"{service.TEXT_MIN_LENGTH} to {service.TEXT_MAX_LENGTH} characters. Leave out "
        "names, amounts and anything else from somebody's books: only the operator reads "
        "it, and nobody can tell who sent it to ask.",
    )
    page: str | None = Field(
        default=None,
        max_length=4 * PAGE_LENGTH,
        description="Where it happened: a page («/faktura/») or a route "
        "(«POST /api/v1/companies/{company_id}/faktura»). Optional.",
    )
    source: FeedbackSource = Field(
        default=FeedbackSource.PERSON,
        description="agent when an AI agent or a program is sending this on its own account; "
        "person when a person wrote it, even if an agent sends it for them.",
    )
    agent_name: str | None = Field(
        default=None,
        max_length=4 * AGENT_NAME_LENGTH,
        description="The agent's or program's name («Claude», «mitt-skript»), when source is "
        "agent. Ignored otherwise.",
    )
    contact_email: str | None = Field(
        default=None,
        max_length=4 * CONTACT_EMAIL_LENGTH,
        description="Optional e-mail address if the sender wants a direct reply from Myntos. "
        "Leave omitted or null to stay completely anonymous. Never populated from a session, "
        "never shown publicly, and deleted if the item is withdrawn or purged after closing. "
        "An AI agent must only fill this in when the person explicitly asked to be contacted at "
        "that address.",
    )


class FeedbackSent(BaseModel):
    reference: str = Field(
        description="The only key to this item: shown once, stored only as a digest. Keep it "
        "to read the answer and to withdraw what was sent."
    )
    number: int
    status: FeedbackStatus
    created_at: datetime
    url: str = Field(description="The page where a person can follow it with the reference.")


class FeedbackItem(BaseModel):
    """One item, as its sender sees it with the reference."""

    number: int
    kind: FeedbackKind
    source: FeedbackSource
    text: str
    page: str | None
    contact_email: str | None
    status: FeedbackStatus
    reply: str | None
    created_at: datetime
    changed_at: datetime | None
    resolved_at: datetime | None
    has_screenshot: bool = False
    screenshot_content_type: str | None = None
    screenshot_byte_size: int | None = None


def _status_url(reference: str) -> str:
    # The fragment, like a mailed link (docs/frontend-conventions.md): it never
    # reaches a server log, the static site's included.
    return f"{get_settings().frontend_base_url.rstrip('/')}/tilbakemelding/#ref={reference}"


def _as_item(item: Feedback) -> FeedbackItem:
    return FeedbackItem(
        number=item.id,
        kind=item.kind,
        source=item.source,
        text=item.text,
        page=item.page,
        contact_email=item.contact_email,
        status=item.status,
        reply=item.reply,
        created_at=as_utc(item.created_at),
        changed_at=as_utc(item.changed_at) if item.changed_at else None,
        resolved_at=as_utc(item.resolved_at) if item.resolved_at else None,
        has_screenshot=item.screenshot_storage_key is not None,
        screenshot_content_type=item.screenshot_content_type,
        screenshot_byte_size=item.screenshot_byte_size,
    )


async def _notify(
    post: Mailer,
    mail_to: str,
    item_id: int,
    kind: FeedbackKind,
    source: FeedbackSource,
    unread: int,
) -> None:
    delivery = await post.send(
        feedback_notice(to=mail_to, number=item_id, kind=kind, source=source, unread=unread)
    )
    if not delivery.sent and delivery.error:
        # The feedback is stored whatever the mail does; the operator finds it
        # in the list. Logged without anything from the item but its number.
        logger.warning("Feedback notice for %s not sent: %s", item_id, delivery.error)


@router.post("", status_code=status.HTTP_201_CREATED, openapi_extra=NO_KEY_NEEDED)
async def send_feedback(
    body: FeedbackRequest, db: DbSession, post: OutgoingMail, background: BackgroundTasks
) -> FeedbackSent:
    """Send Myntos a bug report, improvement or wish («tilbakemelding»), anonymously by default.

    Anybody may call this: a person from the feedback window or «Tilbakemelding»
    page, an AI agent that met something in Myntos that did not work or was
    missing, or a developer. No credential is needed and none is read. A session
    cookie or an agent's bearer token sent along is ignored, nothing about the
    caller is collected automatically (no account, company, IP address or user
    agent), and the request is kept out of the server's access log. What is
    stored is the fields of the body (including an optional ``contact_email``
    only when the sender voluntarily provides one for a direct reply) and the
    time.

    The answer holds a ``reference``, shown this once and stored only as a
    digest. It is the only way back to the item: ``GET`` it for the status and
    the operator's reply, ``DELETE`` it to withdraw what was sent (which also
    deletes any ``contact_email``). Lose it and the item can no longer be
    followed through the site, because nothing else ties the row to a session.

    Write in any language, and leave out names, amounts and other content of
    somebody's books. Only the operator reads the text and any ``contact_email``
    (on ``/drift/`` and in ``triage``); nothing submitted here is ever shown
    publicly.

    Refusals:

    - 422 ``invalid_feedback``: the text is under 10 or over 5000 characters
      after trimming, ``page`` or ``agent_name`` is too long, or
      ``contact_email`` is not a valid e-mail address. The detail says which;
      fix it and send again.
    - 429 ``feedback_busy``: more than the hour's cap has arrived from
      everybody together (not from you: nobody is counted separately). Wait
      for ``Retry-After`` seconds.
    - 503 ``feedback_inbox_full``: too much is unread. Try again in a few days,
      or write to kontakt@myntos.no.
    """
    settings = get_settings()
    item, reference = await service.submit(
        db,
        service.Submission(
            kind=body.kind,
            text=body.text,
            page=body.page,
            source=body.source,
            agent_name=body.agent_name,
            contact_email=body.contact_email,
        ),
        max_per_hour=settings.feedback_max_per_hour,
        max_unread=settings.feedback_max_unread,
    )
    # One mail for the first item after a quiet hour, not one per item.
    # Also gated by process-level claim_notice_slot so POST+DELETE cycling
    # cannot reset the quiet hour and flood operator e-mail (SEC-29).
    quiet_hour = utc_now() - timedelta(hours=1)
    if (
        settings.feedback_notify_to
        and post.configured
        and await service.arrived_since(db, quiet_hour, before_id=item.id) == 0
        and service.claim_notice_slot(now=item.created_at)
    ):
        unread = await service.unread_count(db)
        background.add_task(
            _notify, post, settings.feedback_notify_to, item.id, item.kind, item.source, unread
        )
    return FeedbackSent(
        reference=reference,
        number=item.id,
        status=item.status,
        created_at=as_utc(item.created_at),
        url=_status_url(reference),
    )


@router.get("/{reference}", openapi_extra=NO_KEY_NEEDED)
async def get_feedback(reference: Reference, db: DbSession) -> FeedbackItem:
    """One item, by the reference its sender was given: the status and the operator's reply.

    The reference is the only key, so this answers whoever holds it, with the
    text as it was sent. Poll it now and then, not in a loop: the operator
    reads feedback by hand. ``changed_at`` moves when the status or reply
    changes; ``resolved_at`` records when the item was marked ``done``.

    Refusals: 404 ``feedback_not_found`` for a reference that was never given
    out, one that was withdrawn, and one whose item was deleted after it was
    closed. They cannot be told apart, because nothing else names an item.
    """
    return _as_item(await service.find(db, reference))


@router.put("/{reference}/skjermbilde", openapi_extra=NO_KEY_NEEDED)
async def attach_feedback_screenshot(
    reference: Reference,
    db: DbSession,
    storage: Storage,
    file: Annotated[
        UploadFile,
        File(
            ...,
            description="Optional screenshot (PNG, JPEG, or WebP, max 5 MB). "
            "Re-encoded in an isolated process to strip all EXIF/GPS metadata.",
        ),
    ],
) -> FeedbackItem:
    """Attach or replace one optional screenshot on a new feedback item.

    Authorised only by the one-time secret ``reference`` returned by
    ``POST /api/v1/tilbakemeldinger``: no login, cookie, or API key is read,
    and the route is kept out of the server's access log. The image is
    re-encoded in an isolated subprocess to strip all EXIF/ICC/text metadata,
    stored encrypted in the EEA document store, never sent over e-mail, and
    deleted whenever the item is withdrawn or purged after closing.

    Refusals: 404 ``feedback_not_found`` for an unknown reference; 422
    ``invalid_feedback`` when the item is no longer ``new``, the file exceeds
    5 MB, or the image is not a valid PNG, JPEG, or WebP.
    """
    item = await service.find(db, reference)
    if item.status is not FeedbackStatus.NEW:
        raise InvalidFeedbackError(
            "Skjermbilde kan bare legges til mens tilbakemeldingen fortsatt er ny."
        )
    service.check_screenshot_upload_rate_limit(max_per_hour=get_settings().feedback_max_per_hour)
    # Release the checked-out DB connection before reading upload bytes,
    # spawning the EXIF-stripping subprocess, or uploading to R2 so concurrent
    # anonymous uploads cannot exhaust the PostgreSQL connection pool.
    await release_db_before_io(db)
    raw = await read_upload_capped(file, max_bytes=attachments.MAX_SCREENSHOT_BYTES)
    updated = await attachments.attach_screenshot(db, storage, item, raw)
    return _as_item(updated)


@router.get("/{reference}/skjermbilde", openapi_extra=NO_KEY_NEEDED)
async def get_feedback_screenshot(
    reference: Reference, db: DbSession, storage: Storage
) -> Response:
    """Download the sanitised screenshot attached to ``reference``.

    Only whoever holds the one-time secret ``reference`` can fetch this image.
    Refusals: 404 ``feedback_not_found`` when the reference is unknown or the
    item has no screenshot attached.
    """
    item = await service.find(db, reference)
    await release_db_before_io(db)
    data, content_type = await attachments.load_screenshot(storage, item)
    ext = "png" if content_type == "image/png" else "jpg"
    return file_response(
        data,
        media_type=content_type,
        filename=f"tilbakemelding-skjermbilde.{ext}",
        disposition="inline",
        fallback=f"tilbakemelding-skjermbilde.{ext}",
        extra_headers={"Cache-Control": "no-store"},
    )


@router.delete("/{reference}", status_code=status.HTTP_204_NO_CONTENT, openapi_extra=NO_KEY_NEEDED)
async def withdraw_feedback(reference: Reference, db: DbSession, storage: Storage) -> None:
    """Withdraw what was sent: the item is deleted, including any contact e-mail and screenshot.

    For the holder of the reference only, and the only way to erase an item,
    since nothing else ties it to anybody. Cannot be undone. An agent should
    do this only when the person it works for asks.

    Refusals: 404 ``feedback_not_found``, as for reading it.
    """
    await service.withdraw(db, reference, storage=storage)
