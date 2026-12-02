"""Aggregate deployment statistics for the operator's page, ``/drift/``.

Every number here is a deployment-wide count and names no company, person,
organisation number or amount. That keeps ``GET /api/v1/drift/statistikk``
inside the same boundary as the server's error log (docs/operator.md,
docs/data-sharing.md): operational visibility for whoever runs the deployment,
with nothing that points back at any set of books.

Tier counts follow :mod:`myntos.domain.ki.service` directly: for each open
company (``closed_at IS NULL``), an active monthly :class:`KiSubscription`
outranks a running legacy one-off :class:`KiPeriod`, and every remaining open
company is counted under ``free`` («Gratis»). Filtering running subscriptions
and periods in Python with :func:`is_subscription_active` and
:func:`is_period_running` guarantees identical timezone behaviour on PostgreSQL
and SQLite and keeps one source of truth for what counts as an active plan.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Select, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.core.clock import as_utc, utc_now
from myntos.domain.analyse.models import KiReport, KiRun, RunKind, RunStatus
from myntos.domain.bilag.models import Attachment
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.identity.models import User
from myntos.domain.ki import plans as ki_plans
from myntos.domain.ki import service as ki_service
from myntos.domain.ki.models import (
    KiPeriod,
    KiPeriodStatus,
    KiSubscription,
    KiSubscriptionStatus,
)
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.mva.models import FilingStatus as MvaFilingStatus
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import (
    PeppolIncomingDocument,
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

_RECENT_DAYS = 30
_OSLO = ZoneInfo("Europe/Oslo")
_KI_KINDS = tuple(kind.value for kind in RunKind)
_KI_STATUSES = (
    RunStatus.DONE.value,
    RunStatus.FAILED.value,
    RunStatus.CANCELLED.value,
    RunStatus.RUNNING.value,
    RunStatus.QUEUED.value,
)

# Derived from each filing enum's own ``is_filed`` predicate so a status added
# later is counted here without drifting from what the filing modules consider
# submitted.
_FILED_MVA = tuple(status.value for status in MvaFilingStatus if status.is_filed)
_FILED_SKATT = tuple(status.value for status in SkattemeldingStatus if status.is_filed)
_FILED_AKSJONAER = tuple(status.value for status in AksjonaerFilingStatus if status.is_filed)
_FILED_AARSREGNSKAP = tuple(status.value for status in AarsregnskapFilingStatus if status.is_filed)


@dataclass(frozen=True)
class CompanyStats:
    active: int
    verified: int
    with_books: int
    closed: int
    users: int


@dataclass(frozen=True)
class CompanyHistoryPoint:
    """One calendar day (Europe/Oslo) in the deployment's company growth series."""

    day: date
    active: int
    verified: int
    created: int
    closed: int


@dataclass(frozen=True)
class TierCount:
    code: str
    name: str
    companies: int
    canceling: int


@dataclass(frozen=True)
class InvoiceStats:
    issued: int
    credit_notes: int
    drafts: int
    issued_last_30_days: int


@dataclass(frozen=True)
class EhfStats:
    sent: int
    delivered: int
    pending: int
    failed: int
    sent_last_30_days: int
    received: int
    companies_sending: int
    companies_receiving: int


@dataclass(frozen=True)
class ActivityStats:
    vouchers: int
    bilag: int
    mva_filings: int
    skattemelding_filings: int
    aksjonaer_filings: int
    aarsregnskap_filings: int


@dataclass(frozen=True)
class KiAnalysisWindowStats:
    """Aggregate KI analysis run counts in one rolling window (24h, 7d or 30d)."""

    total: int
    by_kind: dict[str, int]
    by_status: dict[str, int]
    tokens_total: int
    tokens_charged: int


@dataclass(frozen=True)
class KiAnalysisStats:
    """Deployment-wide KI analysis counts. Names no company, person, prompt or amount."""

    last_24h: KiAnalysisWindowStats
    last_7d: KiAnalysisWindowStats
    last_30d: KiAnalysisWindowStats
    tokens_total: int
    tokens_charged: int
    failures_by_code: dict[str, int]
    dropped_paragraphs: int
    dyp_reports: int
    revisor_reports: int


@dataclass(frozen=True)
class OperatorStats:
    generated_at: datetime
    companies: CompanyStats
    companies_over_time: tuple[CompanyHistoryPoint, ...]
    tiers: tuple[TierCount, ...]
    invoices: InvoiceStats
    ehf: EhfStats
    activity: ActivityStats
    ki_analyse: KiAnalysisStats


async def _count(db: AsyncSession, query: Select[tuple[int]]) -> int:
    return int(await db.scalar(query) or 0)


async def _companies_over_time(
    db: AsyncSession, *, now: datetime
) -> tuple[CompanyHistoryPoint, ...]:
    """Daily company counts from the earliest company through ``now`` (Europe/Oslo).

    Every day reports the end-of-day open count (``active``), end-of-day
    Altinn-confirmed open count (``verified``), and how many companies were
    created or closed on that calendar day. The final point reconciles with
    ``companies.active`` and ``companies.verified``.
    """
    rows = (
        await db.execute(select(Company.created_at, Company.verified_at, Company.closed_at))
    ).all()
    if not rows:
        return ()

    today = as_utc(now).astimezone(_OSLO).date()
    created_on: Counter[date] = Counter()
    closed_on: Counter[date] = Counter()
    verified_delta: Counter[date] = Counter()
    first_day = today

    for created_at, verified_at, closed_at in rows:
        created_day = as_utc(created_at).astimezone(_OSLO).date()
        closed_day = as_utc(closed_at).astimezone(_OSLO).date() if closed_at is not None else None
        if closed_day is not None and closed_day < created_day:
            created_day = closed_day
        if created_day > today:
            created_day = today
        if closed_day is not None and closed_day > today:
            closed_day = today

        if created_day < first_day:
            first_day = created_day
        created_on[created_day] += 1
        if closed_day is not None:
            closed_on[closed_day] += 1

        if verified_at is not None:
            verified_day = as_utc(verified_at).astimezone(_OSLO).date()
            verified_day = min(max(verified_day, created_day), today)
            if closed_day is None:
                verified_delta[verified_day] += 1
            elif verified_day < closed_day:
                verified_delta[verified_day] += 1
                verified_delta[closed_day] -= 1

    points: list[CompanyHistoryPoint] = []
    active = 0
    verified = 0
    cursor = first_day
    while cursor <= today:
        day_created = created_on.get(cursor, 0)
        day_closed = closed_on.get(cursor, 0)
        active += day_created - day_closed
        verified += verified_delta.get(cursor, 0)
        points.append(
            CompanyHistoryPoint(
                day=cursor,
                active=active,
                verified=verified,
                created=day_created,
                closed=day_closed,
            )
        )
        cursor += timedelta(days=1)
    return tuple(points)


async def _tiers(
    db: AsyncSession, *, active_companies: int, now: datetime
) -> tuple[TierCount, ...]:
    """Group open companies by their current KI tier, summing to ``active_companies``."""
    assigned: dict[int, str] = {}
    canceling_by_plan: Counter[str] = Counter()

    subscriptions = await db.scalars(
        select(KiSubscription)
        .join(Company, Company.id == KiSubscription.company_id)
        .where(
            Company.closed_at.is_(None),
            KiSubscription.status.in_(
                (KiSubscriptionStatus.ACTIVE.value, KiSubscriptionStatus.CANCELING.value)
            ),
        )
    )
    for sub in subscriptions:
        if not ki_service.is_subscription_active(sub, now):
            continue
        assigned[sub.company_id] = sub.plan
        if sub.status == KiSubscriptionStatus.CANCELING.value or sub.cancel_at_period_end:
            canceling_by_plan[sub.plan] += 1

    periods = await db.scalars(
        select(KiPeriod)
        .join(Company, Company.id == KiPeriod.company_id)
        .where(
            Company.closed_at.is_(None),
            KiPeriod.status == KiPeriodStatus.PAID.value,
            KiPeriod.starts_at.is_not(None),
            KiPeriod.ends_at.is_not(None),
        )
        .order_by(KiPeriod.starts_at, KiPeriod.id)
    )
    for period in periods:
        if period.company_id in assigned:
            continue
        if ki_service.is_period_running(period, now):
            assigned[period.company_id] = period.plan

    counts_by_plan: Counter[str] = Counter(assigned.values())
    free_count = max(active_companies - len(assigned), 0)

    tiers: list[TierCount] = [
        TierCount(code="free", name="Gratis", companies=free_count, canceling=0)
    ]
    for plan in ki_plans.PLANS:
        tiers.append(
            TierCount(
                code=plan.code,
                name=plan.name,
                companies=counts_by_plan.pop(plan.code, 0),
                canceling=canceling_by_plan.pop(plan.code, 0),
            )
        )
    # Any retired plan code still running on an active subscription or period
    # stays visible rather than silently disappearing from the total.
    for code in sorted(counts_by_plan):
        tiers.append(
            TierCount(
                code=code,
                name=code,
                companies=counts_by_plan[code],
                canceling=canceling_by_plan.get(code, 0),
            )
        )
    return tuple(tiers)


async def _ki_analysis(db: AsyncSession, *, now: datetime) -> KiAnalysisStats:
    """Collect deployment-wide KI analysis run and report counts (docs/operator.md)."""
    cutoffs = (
        ("24h", now - timedelta(hours=24)),
        ("7d", now - timedelta(days=7)),
        ("30d", now - timedelta(days=30)),
    )
    window_total: dict[str, int] = {name: 0 for name, _ in cutoffs}
    window_kinds: dict[str, dict[str, int]] = {
        name: dict.fromkeys(_KI_KINDS, 0) for name, _ in cutoffs
    }
    window_statuses: dict[str, dict[str, int]] = {
        name: dict.fromkeys(_KI_STATUSES, 0) for name, _ in cutoffs
    }
    window_tokens_total: dict[str, int] = {name: 0 for name, _ in cutoffs}
    window_tokens_charged: dict[str, int] = {name: 0 for name, _ in cutoffs}

    all_tokens_total = 0
    all_tokens_charged = 0
    failures: Counter[str] = Counter()

    run_rows = (
        await db.execute(
            select(
                KiRun.kind,
                KiRun.status,
                KiRun.error_code,
                KiRun.tokens_total,
                KiRun.tokens_charged,
                KiRun.created_at,
            )
        )
    ).all()
    for kind, status, error_code, tokens_total, tokens_charged, created_at in run_rows:
        reported = int(tokens_total or 0)
        charged = int(tokens_charged or 0)
        all_tokens_total += reported
        all_tokens_charged += charged

        if error_code:
            failures[str(error_code)] += 1
        elif status == RunStatus.FAILED.value:
            failures["unknown"] += 1

        if created_at is None:
            continue
        created_utc = as_utc(created_at)
        for name, cutoff in cutoffs:
            if created_utc >= cutoff:
                window_total[name] += 1
                window_kinds[name][kind] = window_kinds[name].get(kind, 0) + 1
                window_statuses[name][status] = window_statuses[name].get(status, 0) + 1
                window_tokens_total[name] += reported
                window_tokens_charged[name] += charged

    dyp_reports = 0
    revisor_reports = 0
    dropped_paragraphs = 0
    report_rows = (await db.execute(select(KiReport.kind, KiReport.body))).all()
    for kind, body in report_rows:
        if kind == RunKind.DYP.value:
            dyp_reports += 1
            if isinstance(body, dict):
                dropped = body.get("dropped_paragraphs", 0)
                if isinstance(dropped, int) and not isinstance(dropped, bool) and dropped > 0:
                    dropped_paragraphs += dropped
        elif kind == RunKind.REVISOR.value:
            revisor_reports += 1

    def _window(name: str) -> KiAnalysisWindowStats:
        return KiAnalysisWindowStats(
            total=window_total[name],
            by_kind=window_kinds[name],
            by_status=window_statuses[name],
            tokens_total=window_tokens_total[name],
            tokens_charged=window_tokens_charged[name],
        )

    return KiAnalysisStats(
        last_24h=_window("24h"),
        last_7d=_window("7d"),
        last_30d=_window("30d"),
        tokens_total=all_tokens_total,
        tokens_charged=all_tokens_charged,
        failures_by_code={code: failures[code] for code in sorted(failures)},
        dropped_paragraphs=dropped_paragraphs,
        dyp_reports=dyp_reports,
        revisor_reports=revisor_reports,
    )


async def collect_stats(db: AsyncSession, *, now: datetime | None = None) -> OperatorStats:
    """Read current aggregate usage counts across the whole deployment."""
    moment = as_utc(now or utc_now())
    recent_cutoff = moment - timedelta(days=_RECENT_DAYS)

    # --- Companies and accounts ------------------------------------------------
    active_companies = await _count(
        db, select(func.count()).select_from(Company).where(Company.closed_at.is_(None))
    )
    verified_companies = await _count(
        db,
        select(func.count())
        .select_from(Company)
        .where(Company.closed_at.is_(None), Company.verified_at.is_not(None)),
    )
    with_books = await _count(
        db,
        select(func.count())
        .select_from(Company)
        .where(
            Company.closed_at.is_(None),
            exists().where(
                Journal.company_id == Company.id,
                Transaction.journal_id == Journal.id,
                Transaction.posted_at.is_not(None),
            ),
        ),
    )
    closed_companies = await _count(
        db, select(func.count()).select_from(Company).where(Company.closed_at.is_not(None))
    )
    active_users = await _count(
        db,
        select(func.count())
        .select_from(User)
        .where(User.deleted_at.is_(None), User.is_active.is_(True)),
    )

    tiers = await _tiers(db, active_companies=active_companies, now=moment)
    companies_over_time = await _companies_over_time(db, now=moment)

    # --- Sales documents (invoices and credit notes) ---------------------------
    invoice_rows = (
        await db.execute(
            select(SalesDocument.document_type, SalesDocument.status, func.count()).group_by(
                SalesDocument.document_type, SalesDocument.status
            )
        )
    ).all()
    invoice_counts: dict[tuple[DocumentType, InvoiceStatus], int] = {
        (doc_type, status): int(total) for doc_type, status, total in invoice_rows
    }
    issued = invoice_counts.get((DocumentType.FAKTURA, InvoiceStatus.UTSTEDT), 0)
    credit_notes = invoice_counts.get((DocumentType.KREDITNOTA, InvoiceStatus.UTSTEDT), 0)
    drafts = sum(
        total for (_, status), total in invoice_counts.items() if status is InvoiceStatus.UTKAST
    )
    issued_last_30_days = await _count(
        db,
        select(func.count())
        .select_from(SalesDocument)
        .where(
            SalesDocument.document_type == DocumentType.FAKTURA,
            SalesDocument.status == InvoiceStatus.UTSTEDT,
            SalesDocument.issued_at.is_not(None),
            SalesDocument.issued_at >= recent_cutoff,
        ),
    )

    # --- EHF over Peppol -------------------------------------------------------
    ehf_rows = (
        await db.execute(
            select(PeppolTransmission.status, func.count()).group_by(PeppolTransmission.status)
        )
    ).all()
    ehf_counts: dict[TransmissionStatus, int] = {status: int(total) for status, total in ehf_rows}
    delivered = ehf_counts.get(TransmissionStatus.DELIVERED, 0)
    pending = ehf_counts.get(TransmissionStatus.PENDING, 0)
    failed = ehf_counts.get(TransmissionStatus.FAILED, 0)
    sent = delivered + pending
    sent_last_30_days = await _count(
        db,
        select(func.count())
        .select_from(PeppolTransmission)
        .where(
            PeppolTransmission.status != TransmissionStatus.FAILED,
            PeppolTransmission.sent_at >= recent_cutoff,
        ),
    )
    received = await _count(db, select(func.count()).select_from(PeppolIncomingDocument))
    companies_sending = await _count(
        db,
        select(func.count())
        .select_from(PeppolRegistration)
        .join(Company, Company.id == PeppolRegistration.company_id)
        .where(Company.closed_at.is_(None), PeppolRegistration.verified_at.is_not(None)),
    )
    companies_receiving = await _count(
        db,
        select(func.count())
        .select_from(PeppolRegistration)
        .join(Company, Company.id == PeppolRegistration.company_id)
        .where(Company.closed_at.is_(None), PeppolRegistration.receiving_enabled.is_(True)),
    )

    # --- Bookkeeping and government filings ------------------------------------
    vouchers = await _count(
        db,
        select(func.count()).select_from(Transaction).where(Transaction.posted_at.is_not(None)),
    )
    bilag = await _count(db, select(func.count()).select_from(Attachment))
    mva_filings = await _count(
        db,
        select(func.count()).select_from(MvaFiling).where(MvaFiling.status.in_(_FILED_MVA)),
    )
    skattemelding_filings = await _count(
        db,
        select(func.count())
        .select_from(SkattemeldingFiling)
        .where(SkattemeldingFiling.status.in_(_FILED_SKATT)),
    )
    aksjonaer_filings = await _count(
        db,
        select(func.count())
        .select_from(AksjonaerFiling)
        .where(AksjonaerFiling.status.in_(_FILED_AKSJONAER)),
    )
    aarsregnskap_filings = await _count(
        db,
        select(func.count())
        .select_from(AarsregnskapFiling)
        .where(AarsregnskapFiling.status.in_(_FILED_AARSREGNSKAP)),
    )

    ki_analyse = await _ki_analysis(db, now=moment)

    return OperatorStats(
        generated_at=moment,
        companies=CompanyStats(
            active=active_companies,
            verified=verified_companies,
            with_books=with_books,
            closed=closed_companies,
            users=active_users,
        ),
        companies_over_time=companies_over_time,
        tiers=tiers,
        invoices=InvoiceStats(
            issued=issued,
            credit_notes=credit_notes,
            drafts=drafts,
            issued_last_30_days=issued_last_30_days,
        ),
        ehf=EhfStats(
            sent=sent,
            delivered=delivered,
            pending=pending,
            failed=failed,
            sent_last_30_days=sent_last_30_days,
            received=received,
            companies_sending=companies_sending,
            companies_receiving=companies_receiving,
        ),
        activity=ActivityStats(
            vouchers=vouchers,
            bilag=bilag,
            mva_filings=mva_filings,
            skattemelding_filings=skattemelding_filings,
            aksjonaer_filings=aksjonaer_filings,
            aarsregnskap_filings=aarsregnskap_filings,
        ),
        ki_analyse=ki_analyse,
    )
