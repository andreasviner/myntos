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
from datetime import datetime, timedelta

from sqlalchemy import Select, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.core.clock import as_utc, utc_now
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
class OperatorStats:
    generated_at: datetime
    companies: CompanyStats
    tiers: tuple[TierCount, ...]
    invoices: InvoiceStats
    ehf: EhfStats
    activity: ActivityStats


async def _count(db: AsyncSession, query: Select[tuple[int]]) -> int:
    return int(await db.scalar(query) or 0)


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

    return OperatorStats(
        generated_at=moment,
        companies=CompanyStats(
            active=active_companies,
            verified=verified_companies,
            with_books=with_books,
            closed=closed_companies,
            users=active_users,
        ),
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
    )
