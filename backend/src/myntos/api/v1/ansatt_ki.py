"""Isolated employee KI chat endpoints for ``timelister.myntos.no`` and ``ansatt.myntos.no``.

Employees share the company's live KI switch, available model levels (Lite,
Medium, Smart, Ultra, plus any company custom AI backend), and company-wide
weekly KI quota — while the models and thread storage are strictly walled off
from the company's books and from colleagues:

- Every thread is persisted with ``scope = 'employee'`` and filtered strictly by
  ``created_by_user_id == user.id`` AND ``company_id == company.id``. Attempting
  to read, append to, or delete a ``'books'`` thread or another employee's thread
  always answers 404 ``ki_chat_thread_not_found``.
- System prompts are assembled exclusively by
  :func:`myntos.domain.ki.employee_chat.build_employee_system_prompt` (zero
  ledger, vouchers, invoices, bank accounts, billing rates, budgets, or
  colleagues' salaries/hours/absences).
- Confirm-before-creating proposals accept ONLY ``registrer_timer`` on an active
  project accessible to the caller.
- ``GET .../ansatt/ki/status`` returns model availability and weekly remaining
  quota percent only — ZERO billing email, plan prices, invoices, or custom
  backend endpoints/credentials.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.v1.ki import (
    KiQuestionMeta,
    KiRequest,
    LevelResponse,
    WeeklyUsageResponse,
    _weekly,
    ki_request,
    paid_stream_gate,
)
from myntos.core.clock import as_utc
from myntos.core.i18n import current_language
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ki import backend as ki_backend
from myntos.domain.ki import chat as ki_chat
from myntos.domain.ki import chat_actions, chat_charts, employee_chat
from myntos.domain.ki import service as ki_service
from myntos.domain.ki.errors import KiModelUnavailableError, KiTurnedOffError
from myntos.domain.ki.models import KiChatMessage, KiChatScope, KiChatThread
from myntos.domain.ki_questions.models import KiQuestionSurface
from myntos.integrations import loynd, vertex

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ansatt-ki"])

_CHAT_MAX_TOKENS = 1400
_SSE_START = "start"
_SSE_DELTA = "delta"
_SSE_ACTION = "forslag"
_SSE_DONE = "ferdig"
_SSE_ERROR = "feil"


# --- Schemas (zero billing/books details) --------------------------------------------


class EmployeeKiStatusResponse(BaseModel):
    """Non-financial KI status for employee portals (shared company quota & models)."""

    ki_enabled: bool = Field(
        description="Whether KI is enabled for this company. Off means no model sees anything."
    )
    model_available: bool = Field(
        description="Whether built-in Løynd or a company custom AI backend is ready to answer."
    )
    levels: list[LevelResponse] = Field(
        description=(
            "Available KI levels (`free`, `medium`, `thinking`, `ultra`) using the company's "
            "plan or custom backend."
        )
    )
    weekly: WeeklyUsageResponse | None = Field(
        default=None,
        description=(
            "Company-wide weekly paid KI quota remaining in percent (0 to 100) and reset time, "
            "or null when running on unlimited «Lite» only. Zero pricing or billing details."
        ),
    )


class EmployeeChatThreadSummaryResponse(BaseModel):
    id: int
    title: str
    message_count: int
    preview: str | None
    created_at: datetime
    updated_at: datetime


class EmployeeChatMessageResponse(BaseModel):
    id: int
    role: str = Field(description="`user` or `assistant`.")
    content: str
    level: loynd.Level | None
    requested_level: loynd.Level | None
    notices: list[str]
    proposed_actions: list[chat_actions.ChatActionProposal] = Field(
        default_factory=list,
        description=(
            "Optional confirm-before-creating `registrer_timer` proposals. Nothing is logged "
            "until confirmed via POST .../ansatt/ki/samtaler/{thread_id}/utfor-forslag."
        ),
    )
    created_at: datetime


class EmployeeChatThreadDetailResponse(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[EmployeeChatMessageResponse]


class CreateEmployeeChatThreadRequest(BaseModel):
    title: str | None = Field(default=None, max_length=160)


class SendEmployeeChatMessageRequest(BaseModel):
    content: str = Field(
        min_length=1,
        max_length=4000,
        description=(
            "Question about your own hours, assigned projects, shifts, vacation, or payslips."
        ),
    )
    level: loynd.Level = Field(
        default=loynd.Level.FREE,
        description="Requested KI level (`free`, `medium`, `thinking`, or `ultra`).",
    )
    surface: employee_chat.EmployeeKiSurface = Field(
        default="timelister",
        description="Originating portal surface: `timelister` or `ansatt`.",
    )


class EmployeeChatTurnResponse(BaseModel):
    thread: EmployeeChatThreadSummaryResponse
    user_message: EmployeeChatMessageResponse
    assistant_message: EmployeeChatMessageResponse
    ki_level: loynd.Level
    notices: list[str]


class ExecuteEmployeeActionRequest(BaseModel):
    """Confirm and execute one ``registrer_timer`` proposal from an employee KI thread."""

    action_id: int | None = Field(
        default=None,
        ge=1,
        description="Persisted proposal id from `assistant_message.proposed_actions`.",
    )
    payload: dict[str, Any] | None = Field(
        default=None,
        description="Inline `registrer_timer` payload when executing without `action_id`.",
    )


class ExecuteEmployeeActionResponse(BaseModel):
    company_id: int
    thread_id: int
    action_id: int
    action_type: chat_actions.ChatActionType
    result_kind: str
    result_id: int
    result_label: str
    result_url: str
    summary: str


def _message_response(
    msg: KiChatMessage,
    *,
    proposed_actions: Sequence[chat_actions.ChatActionProposal] = (),
) -> EmployeeChatMessageResponse:
    return EmployeeChatMessageResponse(
        id=msg.id,
        role=msg.role,
        content=msg.content,
        level=loynd.Level(msg.level) if msg.level else None,
        requested_level=loynd.Level(msg.requested_level) if msg.requested_level else None,
        notices=[str(item) for item in (msg.notices or [])],
        proposed_actions=list(proposed_actions),
        created_at=as_utc(msg.created_at),
    )


def _thread_summary(
    thread: KiChatThread, *, message_count: int, preview: str | None
) -> EmployeeChatThreadSummaryResponse:
    return EmployeeChatThreadSummaryResponse(
        id=thread.id,
        title=thread.title,
        message_count=message_count,
        preview=preview,
        created_at=as_utc(thread.created_at),
        updated_at=as_utc(thread.updated_at),
    )


def _sse_frame(name: str, payload: object) -> str:
    body: object = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    return f"event: {name}\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"


# --- Status (shared company quota & models, zero billing secrets) --------------------


@router.get(
    "/companies/{company_id}/ansatt/ki/status",
    summary="Get employee KI availability and shared weekly quota",
    openapi_extra=KEY_READ,
)
async def employee_ki_status(context: CurrentCompany, db: DbSession) -> EmployeeKiStatusResponse:
    """Return KI availability, active model levels, and shared company weekly quota percent.

    Safe for the zero-books ``ansatt`` role: exposes whether KI is enabled,
    which levels (`free`, `medium`, `thinking`, `ultra`) are available under
    the company's plan or custom backend, and remaining weekly percent — with
    ZERO billing email, plan pricing, invoices, or custom backend URLs.
    Requires ``employee:ki``. Keys need ``read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    company = context.company
    builtin_ready = loynd.is_configured()
    custom_summary = await ki_backend.summary_for_company(db, company.id)
    custom_levels = set(custom_summary.levels) if custom_summary is not None else set()
    model_ready = builtin_ready or bool(custom_levels)
    model = company.ki_enabled and model_ready
    sub = await ki_service.active_subscription(db, company.id)
    current = await ki_service.current(db, company.id)
    quota = await ki_service.weekly_quota(db, company.id, subscription=sub, period=current)
    has_period_value = current is not None and ki_service.has_period_quota(current)
    paid_ok = (
        company.ki_enabled
        and builtin_ready
        and quota is not None
        and not quota.exhausted
        and (sub is not None or has_period_value)
    )
    active_plan_code = (
        sub.plan if sub is not None else (current.plan if current is not None else None)
    )
    ultra_ok = (
        paid_ok
        and vertex.is_configured()
        and ki_service.plan_allows_level(active_plan_code, loynd.Level.ULTRA)
    )

    def _level_available(level: loynd.Level) -> bool:
        if not model:
            return False
        if level in custom_levels:
            return True
        if level is loynd.Level.ULTRA:
            return ultra_ok
        if level.is_paid:
            return paid_ok
        return builtin_ready

    return EmployeeKiStatusResponse(
        ki_enabled=company.ki_enabled,
        model_available=model_ready,
        levels=[
            LevelResponse(
                level=level,
                name=ki_service.level_name(level),
                available=_level_available(level),
            )
            for level in loynd.Level
        ],
        weekly=_weekly(quota) if quota else None,
    )


# --- Private employee chat threads (scope='employee', user_id_filter=user.id) --------


@router.get(
    "/companies/{company_id}/ansatt/ki/samtaler",
    summary="List caller's private employee KI threads",
    openapi_extra=KEY_READ,
)
async def list_employee_chat_threads(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> list[EmployeeChatThreadSummaryResponse]:
    """List saved private employee KI chat threads for the signed-in user in this company.

    Strictly returns only ``scope='employee'`` threads created by ``user.id`` —
    never company accounting (``scope='books'``) threads or other employees'
    conversations. Requires ``employee:ki``. Keys need ``read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    items = await ki_chat.list_threads(
        db,
        company_id=context.company.id,
        scope=KiChatScope.EMPLOYEE.value,
        user_id_filter=user.id,
    )
    return [
        _thread_summary(item.thread, message_count=item.message_count, preview=item.preview)
        for item in items
    ]


@router.post(
    "/companies/{company_id}/ansatt/ki/samtaler",
    status_code=status.HTTP_201_CREATED,
    summary="Create a private employee KI thread",
    openapi_extra=key_write("opprette en privat ansatt-KI-samtale"),
)
async def create_employee_chat_thread(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: CreateEmployeeChatThreadRequest | None = None,
) -> EmployeeChatThreadDetailResponse:
    """Create a new private employee KI chat thread (``scope='employee'``) for the caller.

    Refuses 409 ``ki_turned_off`` when KI is switched off for the company.
    Requires ``employee:ki``. Keys need ``write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    if not context.company.ki_enabled:
        raise KiTurnedOffError("KI er slått av for dette selskapet.")
    from myntos.core.i18n import current_language

    thread = await ki_chat.create_thread(
        db,
        company_id=context.company.id,
        user_id=user.id,
        title=payload.title if payload is not None else None,
        scope=KiChatScope.EMPLOYEE.value,
        language=current_language(),
    )
    return EmployeeChatThreadDetailResponse(
        id=thread.id,
        title=thread.title,
        created_at=as_utc(thread.created_at),
        updated_at=as_utc(thread.updated_at),
        messages=[],
    )


@router.get(
    "/companies/{company_id}/ansatt/ki/samtaler/{thread_id}",
    summary="Read one private employee KI thread",
    openapi_extra=KEY_READ,
)
async def get_employee_chat_thread(
    thread_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> EmployeeChatThreadDetailResponse:
    """Read one private employee KI thread owned by the signed-in user.

    Returns 404 ``ki_chat_thread_not_found`` for any company accounting thread
    (``scope='books'``), another employee's thread, or another company's thread.
    Requires ``employee:ki``. Keys need ``read``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    thread = await ki_chat.get_thread(
        db,
        company_id=context.company.id,
        thread_id=thread_id,
        scope=KiChatScope.EMPLOYEE.value,
        user_id_filter=user.id,
    )
    messages = await ki_chat.list_messages(db, company_id=context.company.id, thread_id=thread.id)
    actions_by_msg = await ki_chat.load_actions_for_messages(
        db, company_id=context.company.id, message_ids=[m.id for m in messages]
    )
    return EmployeeChatThreadDetailResponse(
        id=thread.id,
        title=thread.title,
        created_at=as_utc(thread.created_at),
        updated_at=as_utc(thread.updated_at),
        messages=[
            _message_response(msg, proposed_actions=actions_by_msg.get(msg.id, ()))
            for msg in messages
        ],
    )


@router.delete(
    "/companies/{company_id}/ansatt/ki/samtaler/{thread_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one private employee KI thread",
    openapi_extra=key_write("slette en privat ansatt-KI-samtale"),
)
async def delete_employee_chat_thread(
    thread_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> Response:
    """Delete one private employee KI thread owned by the signed-in user.

    Returns 404 ``ki_chat_thread_not_found`` for accounting threads or another
    employee's thread. Requires ``employee:ki``. Keys need ``write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    await ki_chat.delete_thread(
        db,
        company_id=context.company.id,
        thread_id=thread_id,
        scope=KiChatScope.EMPLOYEE.value,
        user_id_filter=user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Send & stream employee KI turns (shared company quota, zero books) --------------


async def _prepare_employee_turn(
    *,
    db: AsyncSession,
    context: CurrentCompany,
    user: CurrentUser,
    thread_id: int,
    payload: SendEmployeeChatMessageRequest,
) -> tuple[KiChatThread, list[KiChatMessage], KiRequest, str, list[tuple[str, str]]]:
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    if not context.company.ki_enabled:
        raise KiTurnedOffError("KI er slått av for dette selskapet.")
    thread = await ki_chat.get_thread(
        db,
        company_id=context.company.id,
        thread_id=thread_id,
        scope=KiChatScope.EMPLOYEE.value,
        user_id_filter=user.id,
    )
    has_custom = await ki_backend.has_active_custom_backend(db, context.company.id)
    if not loynd.is_configured() and not has_custom:
        raise KiModelUnavailableError("KI-modellen er ikke tilgjengelig i denne installasjonen.")
    prior = await ki_chat.list_messages(db, company_id=context.company.id, thread_id=thread.id)
    actions_by_msg = await ki_chat.load_actions_for_messages(
        db, company_id=context.company.id, message_ids=[m.id for m in prior]
    )
    req_language = current_language()
    req = await ki_request(
        db,
        context.company.id,
        payload.level,
        question=KiQuestionMeta(
            surface=(
                KiQuestionSurface.ANSATT
                if payload.surface == "ansatt"
                else KiQuestionSurface.TIMELISTER
            ),
            text=payload.content,
            route_href="/ki/",
            company_name=context.company.name,
            user_name=user.full_name,
            language=req_language,
        ),
    )
    if req.model.custom is None and not loynd.is_configured():
        raise KiModelUnavailableError(
            "Valgt KI-nivå er ikke satt opp på selskapets egne KI-backend, og innebygd Løynd "
            "er ikke aktivert i denne installasjonen."
        )

    system_prompt = await employee_chat.build_employee_system_prompt(
        db,
        company=context.company,
        user=user,
        role=context.membership.role,
        surface=payload.surface,
        language=req_language,
    )
    history = ki_chat.history_pairs(prior, actions_by_message=actions_by_msg)
    return thread, prior, req, system_prompt, history


@router.post(
    "/companies/{company_id}/ansatt/ki/samtaler/{thread_id}/meldinger",
    summary="Send a message in a private employee KI thread",
    openapi_extra=key_write("sende en melding i privat ansatt-KI"),
)
async def send_employee_chat_message(
    thread_id: int,
    payload: SendEmployeeChatMessageRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> EmployeeChatTurnResponse:
    """Ask a question in a private employee KI chat thread (zero books or colleague access).

    Uses the company's live KI models and shared weekly KI quota, grounded
    strictly in the caller's own hours, assigned projects (without rates),
    shifts, vacation balance, and (on ``surface='ansatt'``) own posted payslips
    and expense claims. Supports confirm-before-creating ``registrer_timer``
    proposals. Requires ``employee:ki``. Keys need ``write``.
    """
    thread, prior, req, system_prompt, history = await _prepare_employee_turn(
        db=db, context=context, user=user, thread_id=thread_id, payload=payload
    )
    try:
        answer = await req.model.complete(
            system=system_prompt,
            prompt=payload.content.strip(),
            max_tokens=_CHAT_MAX_TOKENS,
            history=history,
        )
    except loynd.LoyndError as exc:
        raise KiModelUnavailableError("KI svarte ikke akkurat nå. Prøv igjen om litt.") from exc

    clean_content, validated_actions = await employee_chat.extract_and_validate_employee_actions(
        db,
        company=context.company,
        user=user,
        role=context.membership.role,
        raw_answer=answer,
    )
    clean_content = chat_charts.clean_markdown(clean_content)

    user_msg = await ki_chat.add_user_message(
        db,
        thread=thread,
        content=payload.content,
        requested_level=payload.level.value,
        user_id=user.id,
    )
    notices = await req.finish(db, outcome="action_proposal" if validated_actions else "answered")
    assistant_msg = await ki_chat.add_assistant_message(
        db,
        thread=thread,
        content=clean_content,
        level=req.level.value,
        requested_level=payload.level.value,
        tokens_used=req.model.usage.total,
        cost_nok=req.cost_nok,
        notices=notices,
    )
    saved_actions = await ki_chat.save_proposed_actions(
        db,
        company_id=context.company.id,
        thread_id=thread.id,
        message_id=assistant_msg.id,
        proposals=validated_actions,
    )
    preview = " ".join(assistant_msg.content.split()).strip()[:120]
    if not preview and saved_actions:
        preview = saved_actions[0].title[:120]
    return EmployeeChatTurnResponse(
        thread=_thread_summary(thread, message_count=len(prior) + 2, preview=preview),
        user_message=_message_response(user_msg),
        assistant_message=_message_response(assistant_msg, proposed_actions=saved_actions),
        ki_level=req.level,
        notices=notices,
    )


@router.post(
    "/companies/{company_id}/ansatt/ki/samtaler/{thread_id}/meldinger/strom",
    summary="Stream a reply in a private employee KI thread (SSE)",
    openapi_extra=key_write("sende en melding i privat ansatt-KI"),
)
async def stream_employee_chat_message(
    thread_id: int,
    payload: SendEmployeeChatMessageRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> StreamingResponse:
    """Stream an isolated employee KI answer as Server-Sent Events (SSE).

    Delivers ``start``, repeated ``delta`` (``{"tekst": ...}``), zero or more
    ``forslag`` (validated ``registrer_timer`` proposals), and ``ferdig`` (or
    ``feil``). Shares the company's weekly KI quota with zero books or
    colleague insight. Requires ``employee:ki``. Keys need ``write``.
    """
    thread, prior, req, system_prompt, history = await _prepare_employee_turn(
        db=db, context=context, user=user, thread_id=thread_id, payload=payload
    )
    user_msg = await ki_chat.add_user_message(
        db,
        thread=thread,
        content=payload.content,
        requested_level=payload.level.value,
        user_id=user.id,
    )
    await db.commit()
    prior_count = len(prior)
    prompt_text = payload.content.strip()

    async def frames() -> AsyncIterator[str]:
        action_filter = chat_actions.ActionStreamFilter()
        text_chunks: list[str] = []
        live_actions: list[chat_actions.ChatActionProposal] = []

        async def handle_step(step: chat_actions.ActionStreamStep) -> AsyncIterator[str]:
            if step.text:
                text_chunks.append(step.text)
                yield _sse_frame(_SSE_DELTA, {"tekst": step.text})
            for raw_action in step.action_blocks:
                if len(live_actions) >= chat_actions.MAX_ACTIONS_PER_MESSAGE:
                    continue
                proposal = await employee_chat.validate_employee_action_block(
                    db,
                    company=context.company,
                    user=user,
                    role=context.membership.role,
                    raw_block=raw_action,
                )
                if proposal is None:
                    continue
                live_actions.append(proposal)
                yield _sse_frame(_SSE_ACTION, proposal)

        sem = paid_stream_gate(context.company.id) if req.level.is_paid else None
        acquired = False
        try:
            if sem is not None:
                await sem.acquire()
                acquired = True
            yield _sse_frame(
                _SSE_START,
                {
                    "thread_id": thread.id,
                    "thread_title": thread.title,
                    "user_message": _message_response(user_msg).model_dump(mode="json"),
                    "ki_level": req.level.value,
                },
            )
            async for piece in req.model.stream(
                system=system_prompt,
                prompt=prompt_text,
                max_tokens=_CHAT_MAX_TOKENS,
                history=history,
            ):
                async for frame in handle_step(action_filter.feed(piece)):
                    yield frame
            async for frame in handle_step(action_filter.finish()):
                yield frame

            answer = chat_charts.clean_markdown("".join(text_chunks))
            if not answer and not live_actions:
                logger.warning("Employee KI chat model returned an empty reply")
                yield _sse_frame(
                    _SSE_ERROR,
                    {"melding": "KI ga et tomt svar. Prøv å stille spørsmålet på nytt."},
                )
                return
            notices = await req.finish(
                db, outcome="action_proposal" if live_actions else "answered"
            )
            assistant_msg = await ki_chat.add_assistant_message(
                db,
                thread=thread,
                content=answer,
                level=req.level.value,
                requested_level=payload.level.value,
                tokens_used=req.model.usage.total,
                cost_nok=req.cost_nok,
                notices=notices,
            )
            saved_actions = await ki_chat.save_proposed_actions(
                db,
                company_id=context.company.id,
                thread_id=thread.id,
                message_id=assistant_msg.id,
                proposals=live_actions,
            )
            await db.commit()
            preview = " ".join(assistant_msg.content.split()).strip()[:120]
            if not preview and saved_actions:
                preview = saved_actions[0].title[:120]
            done = EmployeeChatTurnResponse(
                thread=_thread_summary(thread, message_count=prior_count + 2, preview=preview),
                user_message=_message_response(user_msg),
                assistant_message=_message_response(assistant_msg, proposed_actions=saved_actions),
                ki_level=req.level,
                notices=notices,
            )
            yield _sse_frame(_SSE_DONE, done)
        except loynd.LoyndError as error:
            await db.rollback()
            if not error.logged and not isinstance(error, loynd.LoyndNotConfiguredError):
                # Omit exc_info because LoyndError messages may echo prompt text.
                logger.error("Employee KI chat stream failed (%s)", type(error).__name__)
            yield _sse_frame(
                _SSE_ERROR,
                {"melding": "KI svarte ikke akkurat nå. Prøv igjen om litt."},
            )
        except Exception:
            logger.exception("Employee KI chat stream failed mid-response")
            await db.rollback()
            yield _sse_frame(
                _SSE_ERROR,
                {"melding": "Noe gikk galt under svaret. Prøv igjen om litt."},
            )
        finally:
            if sem is not None and acquired:
                sem.release()
            if not req.finished:
                await asyncio.shield(req.finish_best_effort(request))

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/companies/{company_id}/ansatt/ki/samtaler/{thread_id}/utfor-forslag",
    status_code=status.HTTP_201_CREATED,
    summary="Confirm and execute a registrer_timer proposal from employee KI",
    openapi_extra=key_write("registrere timer fra forslag i ansatt-KI"),
)
async def execute_employee_chat_proposal(
    thread_id: int,
    payload: ExecuteEmployeeActionRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ExecuteEmployeeActionResponse:
    """Confirm and execute one ``registrer_timer`` proposal in a private employee KI thread.

    Strictly verifies that the thread has ``scope='employee'`` and belongs to
    ``user.id``, accepts ONLY ``registrer_timer``, prevents double-execution
    (409 ``chat_action_already_executed``), and delegates to
    ``timer.self_service.create_self_time_entry`` (enforcing project access and
    locked timesheet periods). Requires ``employee:ki`` and ``time:self:write``.
    Keys need ``write``.
    """
    require_permission(context.membership.role, Permission.EMPLOYEE_KI)
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    thread = await ki_chat.get_thread(
        db,
        company_id=context.company.id,
        thread_id=thread_id,
        scope=KiChatScope.EMPLOYEE.value,
        user_id_filter=user.id,
    )
    result = await employee_chat.execute_employee_action(
        db,
        company=context.company,
        user=user,
        role=context.membership.role,
        thread=thread,
        action_id=payload.action_id,
        payload=payload.payload,
    )
    return ExecuteEmployeeActionResponse(
        company_id=context.company.id,
        thread_id=thread.id,
        action_id=result.action_id,
        action_type=result.action_type,
        result_kind=result.result_kind,
        result_id=result.result_id,
        result_label=result.result_label,
        result_url=result.result_url,
        summary=result.summary,
    )
