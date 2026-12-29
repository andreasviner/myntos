"""Read and answer feedback, on the machine Myntos runs on.

The operator's page (``/drift/``, docs/operator.md) reads the same items and
sets their status. Replying and deleting are only here, on purpose: a reply
reaches the sender and a deletion cannot be undone, so they need the shell,
which is already the operator's, and not a key that could leak. Feedback is
never shown publicly. This reads the database the backend reads
(``<repo>/.env``) and nothing more. docs/feedback.md has the whole workflow.

    uv run python -m myntos.domain.feedback.triage list            # unread
    uv run python -m myntos.domain.feedback.triage list --status all
    uv run python -m myntos.domain.feedback.triage show 12
    uv run python -m myntos.domain.feedback.triage reply 12 "Rettet i dag."
    uv run python -m myntos.domain.feedback.triage status 12 planned
    uv run python -m myntos.domain.feedback.triage delete 12       # spam
    uv run python -m myntos.domain.feedback.triage purge           # what the daily job does

Run from ``backend/`` on the production box, this is production's feedback.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.core.mail import Mailer, build_mailer
from myntos.db.session import get_engine, get_session_factory
from myntos.domain.feedback import attachments, service
from myntos.domain.feedback.errors import FeedbackError
from myntos.domain.feedback.mail import KIND_LABELS, feedback_reply
from myntos.domain.feedback.models import Feedback, FeedbackStatus
from myntos.storage import get_storage
from myntos.storage.base import DocumentStorage

_ALL = "all"


def _build_mailer() -> Mailer:
    """Seam for tests to inject a recording mailer without touching global settings."""
    return build_mailer(get_settings())


def _build_storage() -> DocumentStorage:
    """Seam for tests to inject document storage when deleting feedback screenshots."""
    return get_storage(get_settings())


def _safe_terminal(value: str | None) -> str:
    if not value:
        return ""
    return service.strip_terminal_controls(value)


def _line(item: Feedback) -> str:
    clean_text = _safe_terminal(item.text)
    first = clean_text.splitlines()[0] if clean_text else ""
    if len(first) > 70:
        first = first[:67] + "..."
    when = as_utc(item.created_at).strftime("%Y-%m-%d %H:%M")
    kind = KIND_LABELS[item.kind]
    return f"{item.id:>5}  {when}  {item.status.value:<8} {kind:<10} {first}"


def _show(item: Feedback) -> str:
    agent_name = _safe_terminal(item.agent_name)
    page = _safe_terminal(item.page)
    contact_email = _safe_terminal(item.contact_email)
    body_text = _safe_terminal(item.text)
    rows = [
        f"Number:   {item.id}",
        f"Kind:     {KIND_LABELS[item.kind]} ({item.kind.value})",
        f"From:     {item.source.value}" + (f", calls itself «{agent_name}»" if agent_name else ""),
        f"Page:     {page or '-'}",
        f"Contact:  {contact_email or '-'}",
        f"Received: {as_utc(item.created_at).isoformat(timespec='minutes')}",
        *(
            [f"Resolved: {as_utc(item.resolved_at).isoformat(timespec='minutes')}"]
            if item.resolved_at
            else []
        ),
        f"Status:   {item.status.value}",
        *(
            [
                f"Screen:   yes ({item.screenshot_content_type or 'image'}, "
                f"{item.screenshot_byte_size or 0} B)"
            ]
            if item.screenshot_storage_key
            else []
        ),
        "",
        # Shown as data. Somebody wrote this to be read by whoever reads it,
        # and if the operator's terminal has an assistant in it, that is it.
        "--- text, as sent (untrusted) ---",
        body_text,
        "--- end ---",
    ]
    if item.reply:
        rows += ["", "Reply:", _safe_terminal(item.reply)]
    return "\n".join(rows)


async def _run(action: Callable[[AsyncSession], Awaitable[str]]) -> str:
    try:
        async with get_session_factory()() as db:
            output = await action(db)
            await db.commit()
            return output
    finally:
        # Close the pool inside the loop that opened it; asyncio.run closes
        # the loop next, and a connection left open across that is an error
        # at exit rather than a clean one.
        await get_engine().dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m myntos.domain.feedback.triage",
        description="Read and answer the feedback sent to Myntos.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list", help="list feedback, unread by default")
    listing.add_argument(
        "--status",
        default=FeedbackStatus.NEW.value,
        choices=[_ALL, *(status.value for status in FeedbackStatus)],
    )
    show = commands.add_parser("show", help="print one item, with the sender's text")
    show.add_argument("id", type=int)
    reply = commands.add_parser(
        "reply",
        help="answer it; saves on the reference and e-mails contact_email when set",
    )
    reply.add_argument("id", type=int)
    reply.add_argument("text", help="the reply, or - to read it from stdin")
    reply.add_argument(
        "--status",
        default=None,
        choices=[status.value for status in FeedbackStatus],
        help="optional status to set alongside the reply (e.g. done or planned)",
    )
    reply.add_argument(
        "--no-mail",
        action="store_true",
        help="save the reply without e-mailing contact_email",
    )
    status = commands.add_parser("status", help="set where it has got to")
    status.add_argument("id", type=int)
    status.add_argument("status", choices=[status.value for status in FeedbackStatus])
    remove = commands.add_parser("delete", help="delete it, for spam or by request")
    remove.add_argument("id", type=int)
    commands.add_parser("purge", help="delete what was closed longer ago than the retention")

    args = parser.parse_args(argv)

    async def action(db: AsyncSession) -> str:
        if args.command == "list":
            chosen = None if args.status == _ALL else FeedbackStatus(args.status)
            items = await service.for_operator(db, status=chosen)
            return "\n".join(_line(item) for item in items) or "Nothing."
        if args.command == "purge":
            days = get_settings().feedback_retention_days
            purged = await service.purge_closed(db, retention_days=days, storage=_build_storage)
            return f"Deleted {purged}."
        item = await service.get(
            db, args.id, for_update=(args.command in {"show", "reply", "status", "delete"})
        )
        if args.command == "show":
            if item.status is FeedbackStatus.NEW:
                # Read is what showing it is; the unread cap counts what has not been.
                service.set_status(item, FeedbackStatus.READ)
            return _show(item)
        if args.command == "reply":
            text = sys.stdin.read() if args.text == "-" else args.text
            service.set_reply(item, text)
            if args.status is not None:
                service.set_status(item, FeedbackStatus(args.status))
            contact_email = item.contact_email
            saved_reply = item.reply
            item_id = item.id
            item_kind = item.kind
            item_created_at = item.created_at
            # Commit before sending mail so a relay error never rolls back the saved reply.
            await db.commit()
            if not saved_reply:
                return f"Cleared reply on {item_id}."
            if args.no_mail:
                return f"Replied to {item_id} (e-mail skipped via --no-mail)."
            if not contact_email:
                return f"Replied to {item_id} (no contact e-mail on item)."
            mailer = _build_mailer()
            if not mailer.configured:
                return f"Replied to {item_id} (e-mail not sent: no mail transport configured)."
            delivery = await mailer.send(
                feedback_reply(
                    to=contact_email,
                    number=item_id,
                    kind=item_kind,
                    reply=saved_reply,
                    created_at=item_created_at,
                )
            )
            if delivery.sent:
                return f"Replied to {item_id} (e-mail handed to {type(mailer).__name__})."
            return (
                f"Replied to {item_id} "
                f"(WARNING: e-mail not sent: {delivery.error or 'unknown error'})."
            )
        if args.command == "status":
            service.set_status(item, FeedbackStatus(args.status))
            return f"{item.id} is {args.status}."
        screenshot_key = item.screenshot_storage_key
        await db.delete(item)
        await db.commit()
        if screenshot_key:
            await attachments.delete_screenshot_object(_build_storage(), screenshot_key)
        return f"Deleted {item.id}."

    try:
        print(asyncio.run(_run(action)))
    except FeedbackError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    raise SystemExit(main())
