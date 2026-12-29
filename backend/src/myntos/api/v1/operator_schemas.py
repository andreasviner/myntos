"""Pydantic response and request schemas for :mod:`myntos.api.v1.operator`."""

from __future__ import annotations

from datetime import date as calendar_date
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from myntos.domain.feedback import service as feedback
from myntos.domain.feedback.models import FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.server_errors.service import ServerErrorStatus
from myntos.domain.status.models import IncidentImpact, IncidentStatus

AgentWorkState = Literal["idle", "queued", "working", "blocked"]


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
    resolved_at: datetime | None
    has_screenshot: bool = False


class FeedbackStatusChange(BaseModel):
    status: FeedbackStatus


class FeedbackMailSend(BaseModel):
    """One-off e-mail message sent directly to a feedback item's registered contact address."""

    message: str = Field(
        max_length=4 * feedback.TEXT_MAX_LENGTH,
        description="The operator's custom message (1 to 5000 characters). Sent directly to the "
        "feedback item's registered contact_email and never stored in the database.",
    )
    mark_done: bool = Field(
        default=False,
        description="When true, mark the feedback item as done once the e-mail has been handed "
        "to the mail transport.",
    )


class FeedbackMailResult(BaseModel):
    """Outcome of sending a direct feedback e-mail from ``/drift/``."""

    feedback: OperatorFeedback
    email_sent: bool
    sender: str
    error: str | None = None


class ServerErrorFrame(BaseModel):
    file: str = Field(description="Relative to what installed it: «myntos/saft/jobs.py».")
    line: int
    function: str
    code: str | None = Field(description="The source line, read from the code.")


class AgentWorkStatus(BaseModel):
    """Live unattended model-worker status for one recorded error (zero PII)."""

    state: AgentWorkState = "idle"
    updated_at: datetime | None = None
    note: str | None = None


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
    test: int = Field(
        default=0,
        description="Open practice test companies and developer sandboxes (excluded from active).",
    )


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
    dyp_reports: int = Field(description="Total stored «Dyp analyse» reports.")
    revisor_reports: int = Field(description="Total stored «KI-revisor» reports.")


class OperatorResolutionStats(BaseModel):
    """Aggregate average resolution time for solved bug reports and recorded errors."""

    bug_reports_resolved: int = Field(
        description="Count of bug-kind feedback items marked done with a logged resolved_at."
    )
    bug_reports_avg_resolve_seconds: float | None = Field(
        default=None,
        description=(
            "Average time in seconds from created_at to resolved_at for solved bug reports."
        ),
    )
    errors_resolved: int = Field(
        description="Count of recorded server/client error kinds currently marked resolved."
    )
    errors_avg_resolve_seconds: float | None = Field(
        default=None,
        description=(
            "Average time in seconds from first_seen_at to resolved_at for resolved errors."
        ),
    )


class OperatorOpenBankingStats(BaseModel):
    """Strictly zero-PII aggregate Open Banking (PSD2) metrics across the deployment."""

    environment: Literal["sandbox", "production"] = Field(
        description="Active ZTL PSD2 environment (`sandbox` or `production`)."
    )
    configured: bool = Field(
        description="Whether ZTL OAuth2 client credentials are configured on this server."
    )
    webhook_configured: bool = Field(
        description="Whether the inbound ZTL webhook signing secret is configured."
    )
    onboarded_companies_accepted: int = Field(
        description="Distinct open companies whose ZTL onboarding status is Accepted."
    )
    onboardings_in_progress: int = Field(
        description="Distinct open companies with a non-final ZTL onboarding in progress."
    )
    active_consents: int = Field(
        description=(
            "Currently active (including expiring-soon) PSD2 bank consents on open companies."
        )
    )
    expiring_consents: int = Field(
        description="Subset of active consents currently inside the 14-day BankID renewal window."
    )
    connected_accounts: int = Field(
        description="Connected PSD2 bank accounts linked to currently active consents."
    )
    payments_last_30d_total: int = Field(
        description="Total PSD2 payment and payroll instructions created in the last 30 days."
    )
    payments_last_30d_completed: int = Field(
        description="PSD2 instructions created in the last 30 days with status Completed."
    )
    payments_last_30d_failed: int = Field(
        description="PSD2 instructions created in the last 30 days with status Rejected or Failed."
    )
    payments_pending_now: int = Field(
        description=(
            "Non-final PSD2 instructions on open companies currently awaiting signing or execution."
        )
    )
    inbound_webhooks_last_24h: int = Field(
        description="Verified inbound ZTL webhook events recorded in the last 24 hours."
    )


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
    resolution: OperatorResolutionStats
    open_banking: OperatorOpenBankingStats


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
    affected_components: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list, max_length=20
    )
    started_at: datetime | None = None


class OperatorStatusIncidentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=4000)
    status: IncidentStatus | None = None
    impact: IncidentImpact | None = None
    affected_components: list[Annotated[str, Field(max_length=64)]] | None = Field(
        default=None, max_length=20
    )
