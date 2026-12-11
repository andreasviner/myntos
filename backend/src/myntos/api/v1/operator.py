"""The operator's page, ``/drift/``: deployment statistics, every stranger's feedback,
and the server's failures.

Five core routes, all behind the operator key (:func:`myntos.api.deps.require_operator`)
and none reachable with a person's session or an agent's key. What they show
belongs to no company: aggregate usage counts across the deployment (naming no
company, person or amount), the words strangers sent through the feedback box,
and what failed on the server, recorded without anybody's data
(:mod:`myntos.domain.server_errors`). See docs/operator.md.

Optional plugins (such as Myntos KI) enrich ``/drift/statistikk`` via
:mod:`myntos.ext` and mount plugin-specific routes (such as
``/drift/ki-sporsmal``) alongside this router.

What they may change is chosen for a key that has leaked. The status of a
feedback item and whether a failure is resolved: wrong values there cost the
operator a re-read. Replying, publishing and deleting stay in the shell
(``python -m myntos.domain.feedback.triage``), because a reply reaches the
sender, a summary reaches the public list, and a deletion cannot be undone,
and a stolen key should be able to do none of them.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from datetime import date as calendar_date
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from myntos import ext
from myntos.api.deps import DbSession, require_operator
from myntos.core.clock import as_utc
from myntos.domain.feedback import service as feedback
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.operator import stats as operator_stats
from myntos.domain.server_errors import service as server_errors
from myntos.domain.server_errors.models import ServerError
from myntos.domain.server_errors.service import ServerErrorStatus
from myntos.domain.status import service as status_service
from myntos.domain.status.models import IncidentImpact, IncidentStatus, StatusIncident

router = APIRouter(prefix="/drift", tags=["drift"], dependencies=[Depends(require_operator)])

# Past this the list is cut, newest kept. The unread cap is 500, so a page of
# that many is everything still waiting at worst.
_FEEDBACK_LIMIT = 500


class _All(StrEnum):
    ALL = "all"


class OperatorFeedback(BaseModel):
    """One item as the operator reads it: the sender's own words included."""

    number: int
    kind: FeedbackKind
    source: FeedbackSource
    agent_name: str | None = Field(description="The name an agent gave itself, on trust.")
    text: str = Field(description="What the sender wrote, untouched. Written by a stranger.")
    page: str | None
    contact_email: str | None = Field(
        description="Optional e-mail address the sender voluntarily entered for a direct reply."
    )
    status: FeedbackStatus
    reply: str | None
    created_at: datetime
    changed_at: datetime | None


class FeedbackStatusChange(BaseModel):
    status: FeedbackStatus


class ServerErrorFrame(BaseModel):
    file: str = Field(description="Relative to what installed it: «myntos/saft/jobs.py».")
    line: int
    function: str
    code: str | None = Field(description="The source line, read from the code.")


AgentWorkState = Literal["idle", "queued", "working", "blocked"]

_WATCHER_DISPATCH_TTL = timedelta(minutes=10)
_WATCHER_WORKING_TTL = timedelta(minutes=60)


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


class AgentWorkStatus(BaseModel):
    """Live unattended model-worker status for one recorded error (zero PII)."""

    state: AgentWorkState = "idle"
    updated_at: datetime | None = None
    note: str | None = None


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
    path = Path(raw_path) if raw_path else _default_watcher_state_path()
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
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
    note = str(rec.get("note")).strip()[:240] if rec.get("note") else None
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


class ServerErrorView(BaseModel):
    """One kind of failure: which code, how often, when. No message and no value from it."""

    number: int
    status: ServerErrorStatus
    exception: str | None = Field(
        description="The qualified type of what was raised; null for an error logged without one."
    )
    causes: list[str] = Field(description="The types it was raised from, outermost first.")
    logger: str
    template: str = Field(description="The log line before its values were put in.")
    route: str | None = Field(
        description="The route as its template, «POST /api/v1/companies/{company_id}/…», when "
        "a request failed; null for work in the background."
    )
    count: int
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    frames: list[ServerErrorFrame] = Field(description="The latest traceback, innermost last.")
    agent_status: AgentWorkStatus = Field(default_factory=AgentWorkStatus)


class ServerErrorStatusChange(BaseModel):
    status: ServerErrorStatus


class OperatorCompanyStats(BaseModel):
    active: int = Field(description="Open companies (not closed/deleted).")
    verified: int = Field(description="Open companies whose ownership is confirmed via Altinn.")
    with_books: int = Field(
        description="Open companies that have at least one posted voucher in their ledger."
    )
    closed: int = Field(
        description="Closed companies kept locked for five-year statutory retention."
    )
    users: int = Field(description="Active user accounts (not deleted tombstones).")


class OperatorCompanyHistoryPoint(BaseModel):
    """One calendar day (Europe/Oslo) of aggregate company counts across the deployment."""

    date: calendar_date = Field(description="Calendar date in Europe/Oslo (ISO YYYY-MM-DD).")
    active: int = Field(description="Open companies at the end of this date.")
    verified: int = Field(description="Open Altinn-confirmed companies at the end of this date.")
    created: int = Field(description="Companies set up on this date.")
    closed: int = Field(description="Companies closed/deleted on this date.")


class OperatorTierStats(BaseModel):
    code: str = Field(
        description="Tier code: `free`, or a KI plan code (`start`, `pluss`, `pro`, or retired)."
    )
    name: str = Field(description="Display name in Norwegian: «Gratis», «KI Start», etc.")
    companies: int = Field(description="Open companies currently on this tier.")
    canceling: int = Field(
        description="Of those companies, how many have a monthly subscription ending at period end."
    )


class OperatorLoginMethodCount(BaseModel):
    code: str = Field(
        description="Sign-in method code: `email`, `google`, `microsoft`, `apple`, or `bankid`."
    )
    name: str = Field(description="Display name in Norwegian: «E-post», «Google», etc.")
    total: int = Field(description="Active users who sign in with this method.")
    confirmed: int = Field(
        description="Of those users, how many belong to at least one open Altinn-confirmed company."
    )
    unconfirmed: int = Field(
        description=(
            "Of those users, how many have no open Altinn-confirmed company "
            "(either only unconfirmed companies or no company yet)."
        )
    )


class OperatorLoginMethodStats(BaseModel):
    """Active users grouped by sign-in method and Altinn confirmation status."""

    total: int = Field(description="Distinct active users (equals `companies.users`).")
    confirmed: int = Field(
        description="Distinct active users belonging to at least one open Altinn-confirmed company."
    )
    unconfirmed: int = Field(
        description="Distinct active users without an open Altinn-confirmed company."
    )
    multi_method: int = Field(
        description=(
            "Distinct active users holding more than one sign-in method "
            "(counted under each method they hold)."
        )
    )
    methods: list[OperatorLoginMethodCount] = Field(
        description="Per-method counts split by Altinn confirmation status."
    )


class OperatorInvoiceStats(BaseModel):
    issued: int = Field(description="Total issued sales invoices (faktura, status utstedt).")
    credit_notes: int = Field(description="Total issued credit notes (kreditnota, status utstedt).")
    drafts: int = Field(description="Unissued invoice and credit note drafts currently saved.")
    issued_last_30_days: int = Field(description="Sales invoices issued in the last 30 days.")


class OperatorEhfStats(BaseModel):
    sent: int = Field(
        description="Outbound EHF transmissions accepted by Peppol (delivered + pending)."
    )
    delivered: int = Field(
        description="Outbound EHF transmissions acknowledged as delivered by the recipient AP."
    )
    pending: int = Field(
        description="Outbound EHF transmissions queued at Ademico and awaiting delivery."
    )
    failed: int = Field(description="Failed outbound EHF transmission attempts.")
    sent_last_30_days: int = Field(
        description="Outbound EHF transmissions (delivered + pending) sent in the last 30 days."
    )
    received: int = Field(description="Incoming EHF documents received over Peppol.")
    companies_sending: int = Field(
        description="Open companies registered and verified to send EHF over Peppol."
    )
    companies_receiving: int = Field(
        description="Open companies published in ELMA/Peppol to receive supplier EHF."
    )


class OperatorActivityStats(BaseModel):
    vouchers: int = Field(description="Total posted ledger vouchers across the deployment.")
    bilag: int = Field(description="Total archived bilag files across the deployment.")
    mva_filings: int = Field(description="MVA-meldinger filed from Myntos (sendt or mottatt).")
    skattemelding_filings: int = Field(
        description="Skattemeldinger filed from Myntos (sendt, hos_revisor or mottatt)."
    )
    aksjonaer_filings: int = Field(
        description="Aksjonærregisteroppgaver (RF-1086) confirmed from Myntos."
    )
    aarsregnskap_filings: int = Field(
        description="Årsregnskap (RR-0002) signed or received from Myntos."
    )


class OperatorKiAnalysisWindowStats(BaseModel):
    total: int = Field(description="Total KI analysis runs started in this window.")
    by_kind: dict[str, int] = Field(
        description="Run counts grouped by kind (`merking`, `dyp`, `revisor`, `rydding`)."
    )
    by_status: dict[str, int] = Field(
        description=(
            "Run counts grouped by status (`done`, `failed`, `cancelled`, `running`, `queued`)."
        )
    )
    tokens_total: int = Field(description="Total reported tokens across runs in this window.")
    tokens_charged: int = Field(description="Total plan-charged tokens across runs in this window.")


class OperatorKiAnalysisStats(BaseModel):
    """Deployment-wide KI analysis metrics. Names no company, person, prompt or amount."""

    last_24h: OperatorKiAnalysisWindowStats
    last_7d: OperatorKiAnalysisWindowStats
    last_30d: OperatorKiAnalysisWindowStats
    tokens_total: int = Field(
        description="All-time total tokens reported by Løynd for analysis runs."
    )
    tokens_charged: int = Field(
        description="All-time total tokens charged to KI plans for analysis runs."
    )
    failures_by_code: dict[str, int] = Field(
        description="All-time counts of failed or interrupted runs grouped by `error_code`."
    )
    dropped_paragraphs: int = Field(
        description="Total prose paragraphs dropped by the number check across `dyp` reports."
    )
    dyp_reports: int = Field(description="Total stored «Dyp KI-analyse» reports.")
    revisor_reports: int = Field(description="Total stored «KI-revisor» reports.")


class OperatorStatsView(BaseModel):
    """Aggregate usage counts across the deployment. Names no company and no person."""

    generated_at: datetime
    companies: OperatorCompanyStats
    companies_over_time: list[OperatorCompanyHistoryPoint] = Field(
        description=(
            "Daily company counts (Europe/Oslo) from the earliest company through today. "
            "Empty when no companies exist; the final entry reconciles with `companies.active` "
            "and `companies.verified`."
        )
    )
    tiers: list[OperatorTierStats] = Field(
        description=(
            "Open companies grouped by current tier. Sums to `companies.active`: on self-hosted "
            "deployments without a plan plugin, all open companies appear under `free`."
        )
    )
    login_methods: OperatorLoginMethodStats = Field(
        description=(
            "Active users grouped by sign-in method (`email`, `google`, `microsoft`, `apple`, "
            "`bankid`) and whether they belong to an open Altinn-confirmed company."
        )
    )
    invoices: OperatorInvoiceStats
    ehf: OperatorEhfStats
    activity: OperatorActivityStats
    ki_analyse: OperatorKiAnalysisStats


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
        frames=[ServerErrorFrame(**frame) for frame in row.frames],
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


@router.put("/tilbakemeldinger/{number}/status")
async def set_feedback_status_for_operator(
    number: int, body: FeedbackStatusChange, db: DbSession
) -> OperatorFeedback:
    """Set a feedback item's status: ``new``, ``read``, ``planned``, ``done`` or ``declined``.

    The sender sees the new status with their reference. ``done`` and
    ``declined`` start the retention period, after which the item is deleted.
    Replying and deleting are done on the machine, not here.

    Refusals: 404 ``feedback_not_found`` for a number with no item; 404
    ``operator_page_off`` and 401 ``not_the_operator`` as for the list.
    """
    item = await feedback.get(db, number)
    feedback.set_status(item, body.status)
    return _feedback_view(item)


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
    row = await server_errors.get(db, number)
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
    )


class OperatorStatusIncident(BaseModel):
    """One public status incident or scheduled maintenance notice managed on ``/drift/``."""

    id: int
    title: str
    body: str
    status: IncidentStatus
    impact: IncidentImpact
    affected_components: list[str]
    started_at: datetime
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class OperatorStatusIncidentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)
    status: IncidentStatus = IncidentStatus.INVESTIGATING
    impact: IncidentImpact = IncidentImpact.MINOR
    affected_components: list[str] = Field(default_factory=list)
    started_at: datetime | None = None


class OperatorStatusIncidentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=4000)
    status: IncidentStatus | None = None
    impact: IncidentImpact | None = None
    affected_components: list[str] | None = None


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
    return _incident_to_view(updated)


@router.delete("/status/hendelser/{incident_id}", status_code=204)
async def delete_status_incident(incident_id: int, db: DbSession) -> None:
    """Delete an incident or maintenance notice from the public status page for good.

    Unlike resolving it, which keeps it in the 90-day history, this leaves no trace.
    """
    await status_service.delete_incident(db, incident_id)
    await db.commit()
