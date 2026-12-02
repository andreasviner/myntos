"""The operator's page, ``/drift/``: deployment statistics, every stranger's feedback,
and the server's failures.

Five routes, all behind the operator key (:func:`myntos.api.deps.require_operator`)
and none reachable with a person's session or an agent's key. What they show
belongs to no company: aggregate usage counts across the deployment (naming no
company, person or amount), the words strangers sent through the feedback box,
and what failed on the server, recorded without anybody's data
(:mod:`myntos.domain.server_errors`). See docs/operator.md.

What they may change is chosen for a key that has leaked. The status of a
feedback item and whether a failure is resolved: wrong values there cost the
operator a re-read. Replying, publishing and deleting stay in the shell
(``python -m myntos.domain.feedback.triage``), because a reply reaches the
sender, a summary reaches the public list, and a deletion cannot be undone,
and a stolen key should be able to do none of them.
"""

from __future__ import annotations

from datetime import date as calendar_date
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from myntos.api.deps import DbSession, require_operator
from myntos.core.clock import as_utc
from myntos.domain.feedback import service as feedback
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.ki_questions import service as ki_questions
from myntos.domain.ki_questions.models import KiQuestionLog, KiQuestionSurface
from myntos.domain.operator import stats as operator_stats
from myntos.domain.server_errors import service as server_errors
from myntos.domain.server_errors.models import ServerError
from myntos.domain.server_errors.service import ServerErrorStatus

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
            "Open companies grouped by current KI tier. Sums to `companies.active`: an active "
            "monthly subscription outranks a legacy running one-off period."
        )
    )
    invoices: OperatorInvoiceStats
    ehf: OperatorEhfStats
    activity: OperatorActivityStats
    ki_analyse: OperatorKiAnalysisStats


class OperatorKiQuestion(BaseModel):
    """One anonymous, PII-redacted question asked to a Myntos AI."""

    number: int
    surface: KiQuestionSurface
    question: str = Field(
        description="PII-redacted question text (names, emails, orgnrs, accounts, amounts masked)."
    )
    outcome: str | None = Field(
        description=(
            "How the AI handled the prompt (e.g. `inline_answer`, `ki_chat`, `navigate`, "
            "`faktura_fyll`, `answered`, `chart`, `action_proposal`, `draft`, `followup`)."
        )
    )
    route_href: str | None = Field(
        description="Normalized static Myntos page path associated with the question, if any."
    )
    ki_level: str | None = Field(description="KI level that handled the request, if known.")
    ki_used: bool = Field(description="Whether an LLM ran (false for deterministic fallback).")
    language: str = Field(description="Request language (`nb` or `en`).")
    redacted: bool = Field(
        description="True when the PII scrubber replaced at least one sensitive token."
    )
    created_at: datetime


class OperatorKiQuestionsView(BaseModel):
    """Anonymous AI questions and 7/30-day counts across every Myntos AI surface."""

    total_7d: int = Field(description="Total logged AI questions in the last 7 days.")
    total_30d: int = Field(description="Total logged AI questions in the last 30 days.")
    by_surface: dict[str, int] = Field(
        description="Last 30 days question count grouped by AI surface."
    )
    by_outcome: dict[str, int] = Field(
        description="Last 30 days question count grouped by handling outcome."
    )
    items: list[OperatorKiQuestion] = Field(description="Matching logged questions, newest first.")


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


def _error_view(row: ServerError) -> ServerErrorView:
    return ServerErrorView(
        number=row.id,
        status=server_errors.status_of(row),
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
    )


def _ki_question_view(row: KiQuestionLog) -> OperatorKiQuestion:
    return OperatorKiQuestion(
        number=row.id,
        surface=KiQuestionSurface(row.surface),
        question=row.question,
        outcome=row.outcome,
        route_href=row.route_href,
        ki_level=row.ki_level,
        ki_used=row.ki_used,
        language=row.language,
        redacted=row.redacted,
        created_at=as_utc(row.created_at),
    )


@router.get("/ki-sporsmal")
async def list_ki_questions_for_operator(
    db: DbSession,
    surface: Annotated[KiQuestionSurface | _All, Query()] = _All.ALL,
    outcome: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> OperatorKiQuestionsView:
    """Anonymous, PII-redacted questions asked to Myntos's AIs, newest first, for the operator.

    Operator key only (``Authorization: Bearer myntos_op_…``); no session or
    agent key opens it. Every question is scrubbed of company names, user names,
    counterparty names, emails, orgnrs, national IDs, bank accounts/IBANs,
    phone numbers, external URLs, and monetary amounts before storage, carries
    no company or user reference, and is purged automatically after 30 days.

    Refusals: 404 ``operator_page_off`` when this deployment has no operator
    key; 401 ``not_the_operator`` for a missing or wrong one.
    """
    chosen_surface = None if surface is _All.ALL else KiQuestionSurface(surface)
    summary = await ki_questions.listing(
        db,
        surface=chosen_surface,
        outcome=outcome,
        q=q,
        limit=limit,
    )
    return OperatorKiQuestionsView(
        total_7d=summary.total_7d,
        total_30d=summary.total_30d,
        by_surface=summary.by_surface,
        by_outcome=summary.by_outcome,
        items=[_ki_question_view(item) for item in summary.items],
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
    return [_error_view(row) for row in await server_errors.listing(db, status=chosen)]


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
    return _error_view(row)


@router.get("/statistikk")
async def get_operator_stats(db: DbSession) -> OperatorStatsView:
    """Aggregate deployment statistics: companies, KI tiers, invoices, EHF, filings and KI analysis.

    Operator key only (``Authorization: Bearer myntos_op_…``); no session or
    agent key opens it. Returns deployment-wide counts only: never a company
    name, organisation number, person, prompt or monetary amount.

    Open companies (``closed_at IS NULL``) are grouped across ``free``
    («Gratis») and every active KI plan (monthly subscriptions outrank legacy
    one-off months), so the tier counts always sum to ``companies.active``.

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
