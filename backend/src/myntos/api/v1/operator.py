"""The operator's page, ``/drift/``: deployment statistics, every stranger's feedback,
and the server's failures.

Core routes, all behind the operator key (:func:`myntos.api.deps.require_operator`)
and none reachable with a person's session or an agent's key. What they show
belongs to no company: aggregate usage counts across the deployment (naming no
company, person or amount), the words strangers sent through the feedback box,
and what failed on the server, recorded without anybody's data
(:mod:`myntos.domain.server_errors`). See docs/operator.md.

Optional plugins (such as Myntos KI) enrich ``/drift/statistikk`` via
:mod:`myntos.ext` and mount plugin-specific routes (such as
``/drift/ki-sporsmal``) alongside this router.

What they may change is chosen for a key that has leaked: the status of a
feedback item, public status notices, whether a failure is resolved, and one
thing that leaves the machine. The owner asked on 2026-12-11 to thank a sender
from the page, so a key may mail a feedback item's own ``contact_email`` from
the contact mailbox. Never another address, never the sender's own words, and
the message is not stored. A stolen key could therefore write to the people
who left an address, as Myntos; that is the price, and the mail guard's
per-recipient limits are what bound it. Stored replies and deletion stay in
the shell (``python -m myntos.domain.feedback.triage``), because a deletion
cannot be undone.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select

from myntos import ext
from myntos.api.deps import DbSession, OutgoingMail, Storage, require_operator
from myntos.api.files import file_response
from myntos.api.v1.operator_schemas import (
    AgentWorkStatus,
    FeedbackMailResult,
    FeedbackMailSend,
    FeedbackStatusChange,
    OperatorActivityStats,
    OperatorCompanyHistoryPoint,
    OperatorCompanyStats,
    OperatorEhfStats,
    OperatorFeedback,
    OperatorInvoiceStats,
    OperatorKiAnalysisStats,
    OperatorKiAnalysisWindowStats,
    OperatorLoginMethodCount,
    OperatorLoginMethodStats,
    OperatorOpenBankingStats,
    OperatorResolutionStats,
    OperatorStatsView,
    OperatorStatusIncident,
    OperatorStatusIncidentCreate,
    OperatorStatusIncidentUpdate,
    OperatorTierStats,
    ServerErrorFrame,
    ServerErrorStatusChange,
    ServerErrorView,
)
from myntos.core import brand
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.core.mail import resolve_sender
from myntos.db.session import release_db_before_io
from myntos.domain.feedback import attachments as feedback_attachments
from myntos.domain.feedback import service as feedback
from myntos.domain.feedback.errors import InvalidFeedbackError
from myntos.domain.feedback.mail import feedback_reply
from myntos.domain.feedback.models import Feedback, FeedbackStatus
from myntos.domain.operator import stats as operator_stats
from myntos.domain.server_errors import service as server_errors
from myntos.domain.server_errors.models import ServerError
from myntos.domain.server_errors.service import ServerErrorStatus
from myntos.domain.status import service as status_service
from myntos.domain.status.models import IncidentImpact, IncidentStatus, StatusIncident

router = APIRouter(
    prefix="/drift",
    tags=["drift"],
    dependencies=[Depends(require_operator)],
    include_in_schema=False,
)

# Past this the list is cut, newest kept. The unread cap is 500, so a page of
# that many is everything still waiting at worst.
_FEEDBACK_LIMIT = 500


class _All(StrEnum):
    ALL = "all"


def _feedback_mail_error(raw: str | None) -> str:
    """Turn a transport or mail-guard refusal into concise Norwegian Bokmål without raw PII."""
    text = (raw or "").casefold()
    if "duplicate email" in text:
        return "En e-post til denne adressen ble nettopp sendt. Vent litt før du prøver igjen."
    if "permanent bounce" in text or "suppressed" in text:
        return "E-postadressen har tidligere blitt avvist av mottakerens e-postserver."
    if "placeholder" in text or "no mail exchanger" in text or "invalid recipient" in text:
        return "E-postadressen ser ikke ut til å kunne motta e-post."
    if "throttled" in text:
        return "For mange e-poster ble sendt på kort tid. Vent litt og prøv igjen."
    return "Kunne ikke sende e-posten akkurat nå. Prøv igjen eller kopier e-postadressen."


_WATCHER_DISPATCH_TTL = timedelta(minutes=10)
_WATCHER_WORKING_TTL = timedelta(minutes=60)
_MAX_WATCHER_STATE_BYTES = 2 * 1024 * 1024


def _default_watcher_state_path() -> Path | None:
    """Resolve optional sibling ``.error-watcher/state.json`` outside the repo root.

    When ``ERROR_WATCHER_STATE_FILE`` is unset, check one directory above the
    repository root (for deployments managed from a workspace parent directory)
    without embedding any host-specific path.
    """
    here = Path(__file__).resolve()
    if len(here.parents) > 6:
        return here.parents[6] / ".error-watcher" / "state.json"
    return None


def _parse_watcher_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _load_watcher_state() -> dict[str, Any] | None:
    raw_path = os.environ.get("ERROR_WATCHER_STATE_FILE", "").strip()
    if not raw_path:
        raw_path = (get_settings().error_watcher_state_file or "").strip()
    path = Path(raw_path) if raw_path else _default_watcher_state_path()
    if path is None or not path.is_file():
        return None
    try:
        if path.stat().st_size > _MAX_WATCHER_STATE_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _resolve_agent_status(
    watcher_state: dict[str, Any] | None,
    *,
    program: str,
    number: int,
    status: ServerErrorStatus,
    now: datetime,
) -> AgentWorkStatus:
    if status != ServerErrorStatus.OPEN or not watcher_state:
        return AgentWorkStatus(state="idle")
    errors_map = watcher_state.get("errors")
    if not isinstance(errors_map, dict):
        return AgentWorkStatus(state="idle")
    rec = errors_map.get(f"{program}#{number}")
    if not isinstance(rec, dict):
        return AgentWorkStatus(state="idle")
    st = str(rec.get("state") or "")
    note = (str(rec.get("note")).strip()[:240] or None) if rec.get("note") else None
    finished = bool(rec.get("run_finished_at"))
    if st == "read" and not finished:
        ts = _parse_watcher_iso(rec.get("read_at")) or _parse_watcher_iso(rec.get("dispatched_at"))
        if ts is not None and (now - ts) < _WATCHER_WORKING_TTL:
            return AgentWorkStatus(state="working", updated_at=ts, note=note)
        return AgentWorkStatus(state="idle")
    if st == "dispatched" and not finished:
        ts = _parse_watcher_iso(rec.get("dispatched_at"))
        if ts is not None and (now - ts) < _WATCHER_DISPATCH_TTL:
            return AgentWorkStatus(state="queued", updated_at=ts, note=note)
        return AgentWorkStatus(state="idle")
    if st == "blocked":
        return AgentWorkStatus(
            state="blocked",
            updated_at=_parse_watcher_iso(rec.get("blocked_at")),
            note=note,
        )
    return AgentWorkStatus(state="idle")


def _feedback_view(item: Feedback) -> OperatorFeedback:
    return OperatorFeedback(
        number=item.id,
        kind=item.kind,
        source=item.source,
        agent_name=item.agent_name,
        text=item.text,
        page=item.page,
        contact_email=item.contact_email,
        status=item.status,
        reply=item.reply,
        created_at=as_utc(item.created_at),
        changed_at=as_utc(item.changed_at) if item.changed_at else None,
        resolved_at=as_utc(item.resolved_at) if item.resolved_at else None,
        has_screenshot=item.screenshot_storage_key is not None,
    )


def _frame_view(frame: dict[str, Any]) -> ServerErrorFrame:
    raw_line = frame.get("line")
    line = raw_line if isinstance(raw_line, int) and not isinstance(raw_line, bool) else 0
    return ServerErrorFrame(
        file=str(frame.get("file") or ""),
        line=line,
        function=str(frame.get("function") or "<unknown>"),
        code=frame.get("code") if isinstance(frame.get("code"), str) else None,
    )


def _error_view(
    row: ServerError,
    *,
    watcher_state: dict[str, Any] | None = None,
    program: str | None = None,
    now: datetime | None = None,
) -> ServerErrorView:
    row_status = server_errors.status_of(row)
    active_program = program or ext.brand().name.strip().lower()
    active_now = now or datetime.now(UTC)
    return ServerErrorView(
        number=row.id,
        status=row_status,
        exception=row.exception,
        causes=list(row.causes),
        logger=row.logger,
        template=row.template,
        route=row.route,
        count=row.count,
        first_seen_at=as_utc(row.first_seen_at),
        last_seen_at=as_utc(row.last_seen_at),
        resolved_at=as_utc(row.resolved_at) if row.resolved_at else None,
        frames=[_frame_view(frame) for frame in row.frames if isinstance(frame, dict)],
        agent_status=_resolve_agent_status(
            watcher_state,
            program=active_program,
            number=row.id,
            status=row_status,
            now=active_now,
        ),
    )


@router.get("/tilbakemeldinger")
async def list_feedback_for_operator(
    db: DbSession,
    status: Annotated[FeedbackStatus | _All, Query()] = _All.ALL,
) -> list[OperatorFeedback]:
    """Every feedback item with the sender's text, newest first, for the operator.

    Operator key only (``Authorization: Bearer myntos_op_…``); no session or
    agent key opens it. ``status`` narrows the list to one state; ``all`` is
    the default. At most 500, the newest.

    Reading the list changes nothing. An item stays ``new`` until its status
    is set, and the unread cap (``FEEDBACK_MAX_UNREAD``) counts those, so set
    what has been read.

    Refusals: 404 ``operator_page_off`` when this deployment has no operator
    key; 401 ``not_the_operator`` for a missing or wrong one.
    """
    chosen = None if status is _All.ALL else FeedbackStatus(status)
    items = await feedback.for_operator(db, status=chosen, limit=_FEEDBACK_LIMIT, newest_first=True)
    return [_feedback_view(item) for item in items]


@router.get("/tilbakemeldinger/{number}/skjermbilde")
async def get_feedback_screenshot_for_operator(
    number: int,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Return the sanitised screenshot attached to one feedback item for the operator.

    Operator key only (``Authorization: Bearer myntos_op_…``). Served with
    ``X-Content-Type-Options: nosniff`` and ``Cache-Control: no-store`` so the
    browser renders the re-encoded raster image without sniffing or caching it.

    Refusals: 404 ``feedback_not_found`` when the item does not exist or has no
    attached screenshot; 404 ``operator_page_off`` and 401 ``not_the_operator``
    as for the list.
    """
    item = await feedback.get(db, number)
    await release_db_before_io(db)
    data, content_type = await feedback_attachments.load_screenshot(storage, item)
    ext_name = "png" if content_type == "image/png" else "jpg"
    return file_response(
        data,
        media_type=content_type,
        filename=f"tilbakemelding-{item.id}.{ext_name}",
        disposition="inline",
        fallback=f"tilbakemelding-{item.id}.{ext_name}",
        extra_headers={"Cache-Control": "no-store"},
    )


@router.put("/tilbakemeldinger/{number}/status")
async def set_feedback_status_for_operator(
    number: int, body: FeedbackStatusChange, db: DbSession
) -> OperatorFeedback:
    """Set a feedback item's status: ``new``, ``read``, ``planned``, ``done`` or ``declined``.

    The sender sees the new status with their reference. ``done`` and
    ``declined`` start the retention period, after which the item is deleted.
    Stored reference replies and deleting stay on the machine; one-off thank-you
    e-mails to a registered ``contact_email`` go through ``POST …/epost``.

    Refusals: 404 ``feedback_not_found`` for a number with no item; 404
    ``operator_page_off`` and 401 ``not_the_operator`` as for the list.
    """
    item = await feedback.get(db, number, for_update=True)
    feedback.set_status(item, body.status)
    return _feedback_view(item)


@router.post("/tilbakemeldinger/{number}/epost")
async def send_feedback_email_for_operator(
    number: int,
    body: FeedbackMailSend,
    db: DbSession,
    post: OutgoingMail,
) -> FeedbackMailResult:
    """Send a one-off thank-you or follow-up e-mail to a feedback sender from ``kontakt@myntos.no``.

    Only reaches the ``contact_email`` the sender voluntarily registered on that
    feedback item (never an arbitrary recipient), never quotes the sender's raw
    submission text so no accounting details travel over outbound mail, and does
    not store the message in the database. When ``mark_done`` is true, the item
    is marked ``done`` once the message is handed to the mail transport; if
    delivery fails or mail is unconfigured, the item's status is left unchanged
    so the operator can retry or copy the address.

    Refusals: 404 ``feedback_not_found`` for a number with no item; 422
    ``invalid_feedback`` if the item has no registered ``contact_email`` or the
    message is blank or too long; 404 ``operator_page_off`` and 401
    ``not_the_operator`` as for the list.
    """
    item = await feedback.get(db, number)
    if not item.contact_email:
        raise InvalidFeedbackError("Tilbakemeldingen har ingen registrert e-postadresse.")
    cleaned = feedback.clean_operator_mail_message(body.message)
    mail = feedback_reply(
        to=item.contact_email,
        number=item.id,
        kind=item.kind,
        reply=cleaned,
        created_at=item.created_at,
    )
    # Only shown to the operator. Unset or unusable MAIL_FROM leaves nothing to
    # send with anyway, so the address the mail asks for is the honest answer.
    try:
        sender = resolve_sender(mail, get_settings())
    except ValueError:
        sender = brand.effective_contact_email() or ""
    if not post.configured:
        return FeedbackMailResult(
            feedback=_feedback_view(item),
            email_sent=False,
            sender=sender,
            error="E-post er ikke satt opp på serveren.",
        )
    item_id = item.id
    fallback_view = _feedback_view(item)
    await release_db_before_io(db)
    delivery = await post.send(mail)
    if not delivery.sent:
        return FeedbackMailResult(
            feedback=fallback_view,
            email_sent=False,
            sender=sender,
            error=_feedback_mail_error(delivery.error),
        )
    # Re-read the row after SMTP I/O so a concurrent status transition (e.g.
    # NEW -> DONE) is never clobbered back to READ and a concurrent CLI
    # deletion does not crash with StaleDataError after delivery succeeded.
    fresh_item = await db.scalar(
        select(Feedback)
        .where(Feedback.id == item_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if fresh_item is None:
        return FeedbackMailResult(
            feedback=fallback_view,
            email_sent=True,
            sender=sender,
        )
    if body.mark_done:
        feedback.set_status(fresh_item, FeedbackStatus.DONE)
    elif fresh_item.status is FeedbackStatus.NEW:
        feedback.set_status(fresh_item, FeedbackStatus.READ)
    return FeedbackMailResult(
        feedback=_feedback_view(fresh_item),
        email_sent=True,
        sender=sender,
    )


@router.get("/feil")
async def list_server_errors(
    db: DbSession,
    status: Annotated[ServerErrorStatus | _All, Query()] = ServerErrorStatus.OPEN,
) -> list[ServerErrorView]:
    """The server's recorded failures, the most recently seen first, for the operator.

    One entry per kind of failure, with how often and when it happened and the
    latest traceback. Recorded without anybody's data: no user, company, IP
    address, exception message or logged value, and the route as its template.
    The machine's journal has the rest at the time ``last_seen_at`` gives.
    ``status`` is ``open`` by default, or ``resolved`` or ``all``. At most 200.

    Refusals: 404 ``operator_page_off`` when this deployment has no operator
    key; 401 ``not_the_operator`` for a missing or wrong one.
    """
    chosen = None if status is _All.ALL else ServerErrorStatus(status)
    watcher_state = _load_watcher_state()
    program = ext.brand().name.strip().lower()
    now = datetime.now(UTC)
    return [
        _error_view(row, watcher_state=watcher_state, program=program, now=now)
        for row in await server_errors.listing(db, status=chosen)
    ]


@router.put("/feil/{number}/status")
async def set_server_error_status(
    number: int, body: ServerErrorStatusChange, db: DbSession
) -> ServerErrorView:
    """Mark a failure ``resolved`` once it is fixed, or ``open`` again.

    A resolved failure that happens again opens again by itself, so resolving
    one whose fix is not deployed yet only hides it until the next time.

    Refusals: 404 ``server_error_not_found`` for a number with no entry; 404
    ``operator_page_off`` and 401 ``not_the_operator`` as for the list.
    """
    row = await server_errors.get(db, number, for_update=True)
    server_errors.set_status(row, body.status)
    return _error_view(
        row,
        watcher_state=_load_watcher_state(),
        program=ext.brand().name.strip().lower(),
        now=datetime.now(UTC),
    )


@router.get("/statistikk")
async def get_operator_stats(db: DbSession) -> OperatorStatsView:
    """Aggregate deployment statistics: companies, logins, tiers, invoices, EHF and filings.

    Operator key only (``Authorization: Bearer myntos_op_…``); no session or
    agent key opens it. Returns deployment-wide counts only: never a company
    name, organisation number, person, prompt or monetary amount.

    Refusals: 404 ``operator_page_off`` when this deployment has no operator
    key; 401 ``not_the_operator`` for a missing or wrong one.
    """
    summary = await operator_stats.collect_stats(db)

    def _ki_window(w: operator_stats.KiAnalysisWindowStats) -> OperatorKiAnalysisWindowStats:
        return OperatorKiAnalysisWindowStats(
            total=w.total,
            by_kind=dict(w.by_kind),
            by_status=dict(w.by_status),
            tokens_total=w.tokens_total,
            tokens_charged=w.tokens_charged,
        )

    return OperatorStatsView(
        generated_at=as_utc(summary.generated_at),
        companies=OperatorCompanyStats(
            active=summary.companies.active,
            verified=summary.companies.verified,
            with_books=summary.companies.with_books,
            closed=summary.companies.closed,
            users=summary.companies.users,
            test=summary.companies.test,
        ),
        companies_over_time=[
            OperatorCompanyHistoryPoint(
                date=point.day,
                active=point.active,
                verified=point.verified,
                created=point.created,
                closed=point.closed,
            )
            for point in summary.companies_over_time
        ],
        tiers=[
            OperatorTierStats(
                code=tier.code,
                name=tier.name,
                companies=tier.companies,
                canceling=tier.canceling,
            )
            for tier in summary.tiers
        ],
        login_methods=OperatorLoginMethodStats(
            total=summary.login_methods.total,
            confirmed=summary.login_methods.confirmed,
            unconfirmed=summary.login_methods.unconfirmed,
            multi_method=summary.login_methods.multi_method,
            methods=[
                OperatorLoginMethodCount(
                    code=method.code,
                    name=method.name,
                    total=method.total,
                    confirmed=method.confirmed,
                    unconfirmed=method.unconfirmed,
                )
                for method in summary.login_methods.methods
            ],
        ),
        invoices=OperatorInvoiceStats(
            issued=summary.invoices.issued,
            credit_notes=summary.invoices.credit_notes,
            drafts=summary.invoices.drafts,
            issued_last_30_days=summary.invoices.issued_last_30_days,
        ),
        ehf=OperatorEhfStats(
            sent=summary.ehf.sent,
            delivered=summary.ehf.delivered,
            pending=summary.ehf.pending,
            failed=summary.ehf.failed,
            sent_last_30_days=summary.ehf.sent_last_30_days,
            received=summary.ehf.received,
            companies_sending=summary.ehf.companies_sending,
            companies_receiving=summary.ehf.companies_receiving,
        ),
        activity=OperatorActivityStats(
            vouchers=summary.activity.vouchers,
            bilag=summary.activity.bilag,
            mva_filings=summary.activity.mva_filings,
            skattemelding_filings=summary.activity.skattemelding_filings,
            aksjonaer_filings=summary.activity.aksjonaer_filings,
            aarsregnskap_filings=summary.activity.aarsregnskap_filings,
        ),
        ki_analyse=OperatorKiAnalysisStats(
            last_24h=_ki_window(summary.ki_analyse.last_24h),
            last_7d=_ki_window(summary.ki_analyse.last_7d),
            last_30d=_ki_window(summary.ki_analyse.last_30d),
            tokens_total=summary.ki_analyse.tokens_total,
            tokens_charged=summary.ki_analyse.tokens_charged,
            failures_by_code=dict(summary.ki_analyse.failures_by_code),
            dropped_paragraphs=summary.ki_analyse.dropped_paragraphs,
            dyp_reports=summary.ki_analyse.dyp_reports,
            revisor_reports=summary.ki_analyse.revisor_reports,
        ),
        resolution=OperatorResolutionStats(
            bug_reports_resolved=summary.resolution.bug_reports_resolved,
            bug_reports_avg_resolve_seconds=summary.resolution.bug_reports_avg_resolve_seconds,
            errors_resolved=summary.resolution.errors_resolved,
            errors_avg_resolve_seconds=summary.resolution.errors_avg_resolve_seconds,
        ),
        open_banking=OperatorOpenBankingStats(
            environment=(
                "production" if summary.open_banking.environment == "production" else "sandbox"
            ),
            configured=summary.open_banking.configured,
            webhook_configured=summary.open_banking.webhook_configured,
            onboarded_companies_accepted=summary.open_banking.onboarded_companies_accepted,
            onboardings_in_progress=summary.open_banking.onboardings_in_progress,
            active_consents=summary.open_banking.active_consents,
            expiring_consents=summary.open_banking.expiring_consents,
            connected_accounts=summary.open_banking.connected_accounts,
            payments_last_30d_total=summary.open_banking.payments_last_30d_total,
            payments_last_30d_completed=summary.open_banking.payments_last_30d_completed,
            payments_last_30d_failed=summary.open_banking.payments_last_30d_failed,
            payments_pending_now=summary.open_banking.payments_pending_now,
            inbound_webhooks_last_24h=summary.open_banking.inbound_webhooks_last_24h,
        ),
    )


def _incident_to_view(inc: StatusIncident) -> OperatorStatusIncident:
    return OperatorStatusIncident(
        id=inc.id,
        title=inc.title,
        body=inc.body,
        status=IncidentStatus(inc.status),
        impact=IncidentImpact(inc.impact),
        affected_components=list(inc.affected_components),
        started_at=as_utc(inc.started_at),
        resolved_at=as_utc(inc.resolved_at) if inc.resolved_at is not None else None,
        created_at=as_utc(inc.created_at),
        updated_at=as_utc(inc.updated_at),
    )


@router.get("/status/hendelser", response_model=list[OperatorStatusIncident])
async def list_status_incidents(db: DbSession) -> list[OperatorStatusIncident]:
    """List the incidents and maintenance notices on the public status page, newest first.

    Open and resolved entries alike (up to 100), so the operator can edit or close them.
    """
    items = await status_service.list_incidents(db)
    return [_incident_to_view(item) for item in items]


@router.post("/status/hendelser", response_model=OperatorStatusIncident, status_code=201)
async def create_status_incident(
    payload: OperatorStatusIncidentCreate,
    db: DbSession,
) -> OperatorStatusIncident:
    """Publish a new incident or scheduled maintenance notice on the public status page.

    It shows in `GET /api/v1/status` at once, among the open incidents until it is resolved.
    """
    created = await status_service.create_incident(
        db,
        title=payload.title,
        body=payload.body,
        status=payload.status,
        impact=payload.impact,
        affected_components=payload.affected_components,
        started_at=payload.started_at,
    )
    await db.commit()
    status_service.invalidate_public_status_cache()
    return _incident_to_view(created)


@router.patch("/status/hendelser/{incident_id}", response_model=OperatorStatusIncident)
async def update_status_incident(
    incident_id: int,
    payload: OperatorStatusIncidentUpdate,
    db: DbSession,
) -> OperatorStatusIncident:
    """Change an incident or maintenance notice on the public status page, or resolve it.

    Resolving stamps when it ended and moves it to the page's 90-day history.
    """
    updated = await status_service.update_incident(
        db,
        incident_id,
        title=payload.title,
        body=payload.body,
        status=payload.status,
        impact=payload.impact,
        affected_components=payload.affected_components,
    )
    await db.commit()
    status_service.invalidate_public_status_cache()
    return _incident_to_view(updated)


@router.delete("/status/hendelser/{incident_id}", status_code=204)
async def delete_status_incident(incident_id: int, db: DbSession) -> None:
    """Delete an incident or maintenance notice from the public status page for good.

    Unlike resolving it, which keeps it in the 90-day history, this leaves no trace.
    """
    await status_service.delete_incident(db, incident_id)
    await db.commit()
    status_service.invalidate_public_status_cache()
