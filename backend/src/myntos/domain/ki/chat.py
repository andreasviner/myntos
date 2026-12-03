"""Saved KI chat threads and messages, strictly scoped to one company.

Every query filters by ``company_id`` so one company can never read, append to,
or delete another company's conversation. Threads are deleted automatically
with the company on purge (``CASCADE``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.i18n import Language
from myntos.domain.ki import chat_actions, chat_charts
from myntos.domain.ki.chat_actions import (
    ChatActionProposal,
    KiChatActionRecord,
    load_actions_for_messages,
    save_proposed_actions,
)
from myntos.domain.ki.errors import KiChatThreadNotFoundError
from myntos.domain.ki.models import KiChatMessage, KiChatScope, KiChatThread

__all__ = [
    "DEFAULT_TITLE",
    "MAX_HISTORY_CHARS",
    "MAX_HISTORY_TURNS",
    "MAX_THINKING_CHARS",
    "MAX_TITLE_CHARS",
    "ThreadSummary",
    "add_assistant_message",
    "add_user_message",
    "create_thread",
    "delete_thread",
    "get_thread",
    "history_pairs",
    "list_messages",
    "list_threads",
    "load_actions_for_messages",
    "save_proposed_actions",
    "seed_initial_turn",
    "title_from_question",
]

DEFAULT_TITLE = "Ny samtale"
DEFAULT_TITLE_EN = "New conversation"
MAX_TITLE_CHARS = 90
MAX_THINKING_CHARS = 24_000
#: Maximum prior user/assistant turns sent as chat history to keep prompts well
#: inside Løynd's 32k context window alongside the full books snapshot.
MAX_HISTORY_TURNS = 10
MAX_HISTORY_CHARS = 12_000


@dataclass(frozen=True)
class ThreadSummary:
    """Thread row paired with message count and preview for the sidebar."""

    thread: KiChatThread
    message_count: int
    preview: str | None


def title_from_question(question: str) -> str:
    """Derive a concise sidebar title from the first question in a thread."""
    cleaned = " ".join(question.split()).strip()
    if not cleaned:
        return DEFAULT_TITLE
    if len(cleaned) <= MAX_TITLE_CHARS:
        return cleaned
    return cleaned[: MAX_TITLE_CHARS - 1].rstrip() + "…"


async def list_threads(
    db: AsyncSession,
    *,
    company_id: int,
    limit: int = 50,
    scope: str = KiChatScope.BOOKS.value,
    user_id_filter: int | None = None,
) -> list[ThreadSummary]:
    """List saved chat threads for ``company_id`` and ``scope``, most recently updated first.

    When ``scope == 'employee'``, ``user_id_filter`` MUST be set so each
    employee sees strictly their own private conversations and never books
    threads or another employee's threads.
    """
    stmt = select(KiChatThread).where(
        KiChatThread.company_id == company_id,
        KiChatThread.scope == scope,
    )
    if user_id_filter is not None:
        stmt = stmt.where(KiChatThread.created_by_user_id == user_id_filter)
    threads = list(
        (
            await db.scalars(
                stmt.order_by(KiChatThread.updated_at.desc(), KiChatThread.id.desc()).limit(limit)
            )
        ).all()
    )
    if not threads:
        return []
    thread_ids = [t.id for t in threads]

    counts_rows = await db.execute(
        select(KiChatMessage.thread_id, func.count(KiChatMessage.id))
        .where(
            KiChatMessage.company_id == company_id,
            KiChatMessage.thread_id.in_(thread_ids),
        )
        .group_by(KiChatMessage.thread_id)
    )
    counts = {int(tid): int(cnt) for tid, cnt in counts_rows}

    # Fetch the newest message per thread for a one-line preview.
    messages = list(
        (
            await db.scalars(
                select(KiChatMessage)
                .where(
                    KiChatMessage.company_id == company_id,
                    KiChatMessage.thread_id.in_(thread_ids),
                )
                .order_by(KiChatMessage.id.desc())
            )
        ).all()
    )
    previews: dict[int, str] = {}
    for msg in messages:
        if msg.thread_id not in previews:
            snippet = " ".join(msg.content.split()).strip()
            if not snippet and msg.charts:
                snippet = chat_charts.preview_for_charts(msg.charts)
            previews[msg.thread_id] = snippet[:120] + ("…" if len(snippet) > 120 else "")

    return [
        ThreadSummary(
            thread=thread,
            message_count=counts.get(thread.id, 0),
            preview=previews.get(thread.id),
        )
        for thread in threads
    ]


async def create_thread(
    db: AsyncSession,
    *,
    company_id: int,
    user_id: int | None,
    title: str | None = None,
    scope: str = KiChatScope.BOOKS.value,
    language: Language = "nb",
) -> KiChatThread:
    """Create a new empty chat thread for ``company_id`` and ``scope``."""
    now = utc_now()
    fallback_title = DEFAULT_TITLE_EN if language == "en" else DEFAULT_TITLE
    clean_title = (title or "").strip()[:160] or fallback_title
    thread = KiChatThread(
        company_id=company_id,
        scope=scope,
        title=clean_title,
        created_by_user_id=user_id,
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    await db.flush()
    return thread


async def get_thread(
    db: AsyncSession,
    *,
    company_id: int,
    thread_id: int,
    scope: str = KiChatScope.BOOKS.value,
    user_id_filter: int | None = None,
) -> KiChatThread:
    """Return one thread belonging to ``company_id`` and ``scope``, or raise 404."""
    stmt = select(KiChatThread).where(
        KiChatThread.id == thread_id,
        KiChatThread.company_id == company_id,
        KiChatThread.scope == scope,
    )
    if user_id_filter is not None:
        stmt = stmt.where(KiChatThread.created_by_user_id == user_id_filter)
    thread: KiChatThread | None = await db.scalar(stmt)
    if thread is None:
        raise KiChatThreadNotFoundError("finner ikke KI-samtalen")
    return thread


async def list_messages(
    db: AsyncSession, *, company_id: int, thread_id: int
) -> list[KiChatMessage]:
    """Return every message in ``thread_id`` in chronological order."""
    rows = await db.scalars(
        select(KiChatMessage)
        .where(
            KiChatMessage.thread_id == thread_id,
            KiChatMessage.company_id == company_id,
        )
        .order_by(KiChatMessage.id.asc())
    )
    return list(rows)


async def delete_thread(
    db: AsyncSession,
    *,
    company_id: int,
    thread_id: int,
    scope: str = KiChatScope.BOOKS.value,
    user_id_filter: int | None = None,
) -> None:
    """Delete a chat thread, its messages, and any action proposals, scoped to ``company_id``."""
    thread = await get_thread(
        db,
        company_id=company_id,
        thread_id=thread_id,
        scope=scope,
        user_id_filter=user_id_filter,
    )
    await db.execute(
        delete(KiChatActionRecord).where(
            KiChatActionRecord.thread_id == thread.id,
            KiChatActionRecord.company_id == company_id,
        )
    )
    await db.execute(
        delete(KiChatMessage).where(
            KiChatMessage.thread_id == thread.id,
            KiChatMessage.company_id == company_id,
        )
    )
    await db.execute(
        delete(KiChatThread).where(
            KiChatThread.id == thread.id,
            KiChatThread.company_id == company_id,
        )
    )
    await db.flush()


def _clean_thinking(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_THINKING_CHARS:
        return cleaned[: MAX_THINKING_CHARS - 1].rstrip() + "…"
    return cleaned


async def add_user_message(
    db: AsyncSession,
    *,
    thread: KiChatThread,
    content: str,
    requested_level: str | None,
    user_id: int | None,
) -> KiChatMessage:
    """Store a user message and auto-title the thread if it still has its default title."""
    now = utc_now()
    if thread.title in (DEFAULT_TITLE, DEFAULT_TITLE_EN):
        thread.title = title_from_question(content)
    thread.updated_at = now
    msg = KiChatMessage(
        thread_id=thread.id,
        company_id=thread.company_id,
        role="user",
        content=content.strip(),
        thinking=None,
        level=None,
        requested_level=requested_level,
        tokens_used=0,
        notices=[],
        charts=[],
        created_by_user_id=user_id,
        created_at=now,
    )
    db.add(msg)
    await db.flush()
    return msg


async def add_assistant_message(
    db: AsyncSession,
    *,
    thread: KiChatThread,
    content: str,
    level: str | None,
    requested_level: str | None,
    tokens_used: int,
    cost_nok: Decimal = Decimal("0.000000"),
    notices: Sequence[str] = (),
    charts: Sequence[dict[str, Any]] = (),
    thinking: str | None = None,
) -> KiChatMessage:
    """Store an assistant reply along with its level, thinking trace, cost, notices, and charts."""
    now = utc_now()
    thread.updated_at = now
    msg = KiChatMessage(
        thread_id=thread.id,
        company_id=thread.company_id,
        role="assistant",
        content=content.strip(),
        thinking=_clean_thinking(thinking),
        level=level,
        requested_level=requested_level,
        tokens_used=max(0, tokens_used),
        cost_nok=max(Decimal("0.000000"), cost_nok),
        notices=list(notices),
        charts=list(charts),
        created_by_user_id=None,
        created_at=now,
    )
    db.add(msg)
    await db.flush()
    return msg


async def seed_initial_turn(
    db: AsyncSession,
    *,
    thread: KiChatThread,
    user_content: str,
    assistant_content: str,
    user_id: int | None,
    level: str | None = None,
    requested_level: str | None = None,
    thinking: str | None = None,
    notices: Sequence[str] = (),
) -> tuple[KiChatMessage, KiChatMessage]:
    """Persist an already-answered front-page exchange as the opening turn of ``thread``.

    Used when the user clicks «Fortsett i KI-chat» from the front-page box so
    the conversation moves cleanly into ``/ki/`` without re-asking the model or
    spending weekly quota a second time.
    """
    user_msg = await add_user_message(
        db,
        thread=thread,
        content=user_content,
        requested_level=requested_level,
        user_id=user_id,
    )
    assistant_msg = await add_assistant_message(
        db,
        thread=thread,
        content=assistant_content,
        level=level,
        requested_level=requested_level,
        tokens_used=0,
        cost_nok=Decimal("0.000000"),
        notices=notices,
        thinking=thinking,
    )
    return user_msg, assistant_msg


def history_pairs(
    messages: Sequence[KiChatMessage],
    *,
    actions_by_message: dict[int, list[ChatActionProposal]] | None = None,
) -> list[tuple[str, str]]:
    """Build bounded ``(asked, answered)`` turn pairs for ``loynd`` from prior messages."""
    all_turns: list[tuple[str, str]] = []
    pending_user: str | None = None
    action_map = actions_by_message or {}
    for msg in messages:
        text = msg.content.strip()
        if msg.role == "assistant" and msg.charts:
            chart_note = chat_charts.history_summary(msg.charts)
            if chart_note:
                text = f"{text}\n\n{chart_note}" if text else chart_note
        if msg.role == "assistant" and msg.id in action_map:
            action_notes = [
                f"[Handlingsforslag ({act.action_type.value}): {act.title} — "
                f"{'utført' if act.executed else 'venter på bekreftelse'}]"
                for act in action_map[msg.id]
            ]
            if action_notes:
                joined = "\n".join(action_notes)
                text = f"{text}\n\n{joined}" if text else joined
        if not text:
            continue
        if len(text) > 2500:
            text = text[:2500] + "…"
        if msg.role == "user":
            pending_user = text
        elif msg.role == "assistant" and pending_user is not None:
            all_turns.append((pending_user, text))
            pending_user = None

    selected: list[tuple[str, str]] = []
    total_chars = 0
    for asked, answered in reversed(all_turns[-MAX_HISTORY_TURNS:]):
        turn_len = len(asked) + len(answered)
        if total_chars + turn_len > MAX_HISTORY_CHARS and selected:
            break
        selected.append((asked, answered))
        total_chars += turn_len
    selected.reverse()
    return selected


def preview_for_actions(proposals: Sequence[chat_actions.ChatActionProposal]) -> str:
    """Sidebar preview fallback when an assistant turn answered purely with an action card."""
    for item in proposals:
        if item.title:
            return f"Forslag: {item.title}"
    return "Handlingsforslag"
