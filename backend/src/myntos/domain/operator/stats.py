"""Aggregate deployment statistics for the operator's page, ``/drift/``.

Every number here is a deployment-wide count and names no company, person,
organisation number or amount. That keeps ``GET /api/v1/drift/statistikk``
inside the same boundary as the server's error log (docs/operator.md,
docs/data-sharing.md): operational visibility for whoever runs the deployment,
with nothing that points back at any set of books.

When an optional KI plugin is installed, tier counts and KI analysis metrics
come from :func:`myntos.ext.operator_tier_counts` and
:func:`myntos.ext.operator_ki_analysis_stats`; on a standalone self-hosted
deployment, every open company counts under ``free`` («Gratis») and the KI
analysis counters stay at zero.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Select, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.core.clock import as_utc, utc_now
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentInstruction,
    BankWebhookEvent,
)
from myntos.domain.bilag.models import Attachment
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackStatus
from myntos.domain.identity.models import CompanyMembership, IdentityProvider, User, UserIdentity
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.mva.models import FilingStatus as MvaFilingStatus
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import (
    PeppolIncomingDocument,
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.domain.server_errors.models import ServerError
from myntos.integrations import open_banking
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

_RECENT_DAYS = 30
_OSLO = ZoneInfo("Europe/Oslo")
_FINAL_ONBOARDING_STATUSES = ("Accepted", "Rejected", "Cancelled")
_FINAL_PAYMENT_STATUSES = ("Completed", "Rejected", "Cancelled", "Failed")
_FAILED_PAYMENT_STATUSES = ("Rejected", "Failed")

# Derived from each filing enum's own ``is_filed`` predicate so a status added
# later is counted here without drifting from what the filing modules consider
# submitted.
_FILED_MVA = tuple(status.value for status in MvaFilingStatus if status.is_filed)
_FILED_SKATT = tuple(status.value for status in SkattemeldingStatus if status.is_filed)
_FILED_AKSJONAER = tuple(status.value for status in AksjonaerFilingStatus if status.is_filed)
_FILED_AARSREGNSKAP = tuple(status.value for status in AarsregnskapFilingStatus if status.is_filed)

_LOGIN_METHODS: tuple[tuple[str, str], ...] = (
    ("email", "E-post"),
    (IdentityProvider.GOOGLE.value, "Google"),
    (IdentityProvider.MICROSOFT.value, "Microsoft"),
    (IdentityProvider.APPLE.value, "Apple"),
    (IdentityProvider.BANKID.value, "BankID"),
)


@dataclass(frozen=True)
class CompanyStats:
    active: int
    verified: int
    with_books: int
    closed: int
    users: int
    test: int = 0


@dataclass(frozen=True)
class CompanyHistoryPoint:
    """One calendar day (Europe/Oslo) in the deployment's company growth series."""

    day: date
    active: int
    verified: int
    created: int
    closed: int


TierCount = ext.OperatorTierCount
KiAnalysisWindowStats = ext.OperatorKiAnalysisWindow
KiAnalysisStats = ext.OperatorKiAnalysisSnapshot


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
class LoginMethodCount:
    """Active users who hold one sign-in method, split by Altinn confirmation."""

    code: str
    name: str
    total: int
    confirmed: int
    unconfirmed: int


@dataclass(frozen=True)
class LoginMethodStats:
    """Active users grouped by sign-in method and Altinn confirmation status.

    Each active user (``deleted_at IS NULL AND is_active IS TRUE``) is counted
    as ``confirmed`` when they hold a :class:`CompanyMembership` on at least
    one open Altinn-confirmed company (``closed_at IS NULL AND verified_at IS
    NOT NULL``), and ``unconfirmed`` otherwise, so ``confirmed + unconfirmed ==
    total == companies.users``.
    """

    total: int
    confirmed: int
    unconfirmed: int
    multi_method: int
    methods: tuple[LoginMethodCount, ...]


@dataclass(frozen=True)
class ResolutionStats:
    """Average resolution times for solved user bug reports and recorded errors."""

    bug_reports_resolved: int
    bug_reports_avg_resolve_seconds: float | None
    errors_resolved: int
    errors_avg_resolve_seconds: float | None


@dataclass(frozen=True)
class OpenBankingStats:
    """Strictly zero-PII aggregate Open Banking (PSD2) metrics across the deployment."""

    environment: str
    configured: bool
    webhook_configured: bool
    onboarded_companies_accepted: int
    onboardings_in_progress: int
    active_consents: int
    expiring_consents: int
    connected_accounts: int
    payments_last_30d_total: int
    payments_last_30d_completed: int
    payments_last_30d_failed: int
    payments_pending_now: int
    inbound_webhooks_last_24h: int


@dataclass(frozen=True)
class OperatorStats:
    generated_at: datetime
    companies: CompanyStats
    companies_over_time: tuple[CompanyHistoryPoint, ...]
    tiers: tuple[TierCount, ...]
    login_methods: LoginMethodStats
    invoices: InvoiceStats
    ehf: EhfStats
    activity: ActivityStats
    ki_analyse: KiAnalysisStats
    resolution: ResolutionStats
    open_banking: OpenBankingStats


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
        await db.execute(
            select(Company.created_at, Company.verified_at, Company.closed_at).where(
                Company.is_test.is_(False)
            )
        )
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
        created_day = min(created_day, today)
        if closed_day is not None and closed_day > today:
            closed_day = today

        first_day = min(first_day, created_day)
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


async def _login_methods(db: AsyncSession) -> LoginMethodStats:
    """Group active users by sign-in method and Altinn confirmation status.

    A BankID account signs in with BankID only (docs/integrations/bankid.md),
    so a ``bankid`` row suppresses any legacy password or other provider.
    Otherwise an active account is counted under each method it holds
    (``password_hash IS NOT NULL`` for ``email``, plus each linked
    :class:`UserIdentity` provider), while ``total``, ``confirmed``,
    ``unconfirmed`` and ``multi_method`` count distinct users.
    """
    user_rows = (
        await db.execute(
            select(User.id, User.password_hash.is_not(None)).where(
                User.deleted_at.is_(None), User.is_active.is_(True)
            )
        )
    ).all()
    if not user_rows:
        return LoginMethodStats(
            total=0,
            confirmed=0,
            unconfirmed=0,
            multi_method=0,
            methods=tuple(
                LoginMethodCount(code=code, name=name, total=0, confirmed=0, unconfirmed=0)
                for code, name in _LOGIN_METHODS
            ),
        )

    has_password_by_user: dict[int, bool] = {
        int(user_id): bool(has_pw) for user_id, has_pw in user_rows
    }

    identity_rows = (
        await db.execute(
            select(UserIdentity.user_id, UserIdentity.provider)
            .join(User, User.id == UserIdentity.user_id)
            .where(User.deleted_at.is_(None), User.is_active.is_(True))
        )
    ).all()
    providers_by_user: dict[int, set[IdentityProvider]] = {}
    for user_id, provider in identity_rows:
        providers_by_user.setdefault(int(user_id), set()).add(provider)

    confirmed_user_ids = {
        int(user_id)
        for user_id in await db.scalars(
            select(CompanyMembership.user_id)
            .distinct()
            .join(Company, Company.id == CompanyMembership.company_id)
            .join(User, User.id == CompanyMembership.user_id)
            .where(
                User.deleted_at.is_(None),
                User.is_active.is_(True),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
                Company.verified_at.is_not(None),
            )
        )
    }

    confirmed_by_method: Counter[str] = Counter()
    unconfirmed_by_method: Counter[str] = Counter()
    confirmed_users = 0
    unconfirmed_users = 0
    multi_method = 0

    for user_id, has_password in has_password_by_user.items():
        is_confirmed = user_id in confirmed_user_ids
        if is_confirmed:
            confirmed_users += 1
        else:
            unconfirmed_users += 1

        providers = providers_by_user.get(user_id, set())
        if IdentityProvider.BANKID in providers:
            user_methods: tuple[str, ...] = (IdentityProvider.BANKID.value,)
        else:
            found: list[str] = []
            if has_password:
                found.append("email")
            for provider in sorted(providers, key=lambda p: p.value):
                found.append(provider.value)
            user_methods = tuple(found)

        if len(user_methods) > 1:
            multi_method += 1

        bucket = confirmed_by_method if is_confirmed else unconfirmed_by_method
        for code in user_methods:
            bucket[code] += 1

    known_codes = {code for code, _ in _LOGIN_METHODS}
    methods: list[LoginMethodCount] = [
        LoginMethodCount(
            code=code,
            name=name,
            total=confirmed_by_method[code] + unconfirmed_by_method[code],
            confirmed=confirmed_by_method[code],
            unconfirmed=unconfirmed_by_method[code],
        )
        for code, name in _LOGIN_METHODS
    ]
    extra_codes = sorted((set(confirmed_by_method) | set(unconfirmed_by_method)) - known_codes)
    for code in extra_codes:
        methods.append(
            LoginMethodCount(
                code=code,
                name=code,
                total=confirmed_by_method[code] + unconfirmed_by_method[code],
                confirmed=confirmed_by_method[code],
                unconfirmed=unconfirmed_by_method[code],
            )
        )

    return LoginMethodStats(
        total=len(has_password_by_user),
        confirmed=confirmed_users,
        unconfirmed=unconfirmed_users,
        multi_method=multi_method,
        methods=tuple(methods),
    )


async def _open_banking_stats(db: AsyncSession, *, now: datetime) -> OpenBankingStats:
    """Collect strictly zero-PII aggregate counts for PSD2 Open Banking."""
    recent_30d = now - timedelta(days=_RECENT_DAYS)
    recent_24h = now - timedelta(hours=24)

    onboarded_accepted = await _count(
        db,
        select(func.count(func.distinct(BankOnboarding.company_id)))
        .select_from(BankOnboarding)
        .join(Company, Company.id == BankOnboarding.company_id)
        .where(
            Company.closed_at.is_(None),
            BankOnboarding.status == "Accepted",
        ),
    )
    onboardings_in_progress = await _count(
        db,
        select(func.count(func.distinct(BankOnboarding.company_id)))
        .select_from(BankOnboarding)
        .join(Company, Company.id == BankOnboarding.company_id)
        .where(
            Company.closed_at.is_(None),
            BankOnboarding.status.notin_(_FINAL_ONBOARDING_STATUSES),
        ),
    )

    candidate_consents = list(
        await db.scalars(
            select(BankConsent)
            .join(Company, Company.id == BankConsent.company_id)
            .where(
                Company.closed_at.is_(None),
                BankConsent.status.in_(
                    (BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value)
                ),
            )
        )
    )
    active_consent_ids: list[int] = []
    expiring_consents = 0
    for consent in candidate_consents:
        health = open_banking.evaluate_consent_health(consent, now=now)
        if health.effective_status in {
            BankConsentStatus.AKTIV.value,
            BankConsentStatus.UTLOP_SNART.value,
        }:
            active_consent_ids.append(consent.id)
            if health.effective_status == BankConsentStatus.UTLOP_SNART.value:
                expiring_consents += 1

    connected_accounts = 0
    for start in range(0, len(active_consent_ids), 500):
        chunk = active_consent_ids[start : start + 500]
        connected_accounts += await _count(
            db,
            select(func.count())
            .select_from(BankConnectedAccount)
            .where(BankConnectedAccount.consent_id.in_(chunk)),
        )

    payments_last_30d_total = await _count(
        db,
        select(func.count())
        .select_from(BankPaymentInstruction)
        .where(BankPaymentInstruction.created_at >= recent_30d),
    )
    payments_last_30d_completed = await _count(
        db,
        select(func.count())
        .select_from(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.created_at >= recent_30d,
            BankPaymentInstruction.status == "Completed",
        ),
    )
    payments_last_30d_failed = await _count(
        db,
        select(func.count())
        .select_from(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.created_at >= recent_30d,
            BankPaymentInstruction.status.in_(_FAILED_PAYMENT_STATUSES),
        ),
    )
    payments_pending_now = await _count(
        db,
        select(func.count())
        .select_from(BankPaymentInstruction)
        .join(Company, Company.id == BankPaymentInstruction.company_id)
        .where(
            Company.closed_at.is_(None),
            BankPaymentInstruction.status.notin_(_FINAL_PAYMENT_STATUSES),
        ),
    )
    inbound_webhooks_last_24h = await _count(
        db,
        select(func.count())
        .select_from(BankWebhookEvent)
        .where(BankWebhookEvent.received_at >= recent_24h),
    )

    return OpenBankingStats(
        environment=open_banking.resolve_environment(),
        configured=open_banking.any_provider_configured(),
        webhook_configured=open_banking.any_webhook_configured(),
        onboarded_companies_accepted=onboarded_accepted,
        onboardings_in_progress=onboardings_in_progress,
        active_consents=len(active_consent_ids),
        expiring_consents=expiring_consents,
        connected_accounts=connected_accounts,
        payments_last_30d_total=payments_last_30d_total,
        payments_last_30d_completed=payments_last_30d_completed,
        payments_last_30d_failed=payments_last_30d_failed,
        payments_pending_now=payments_pending_now,
        inbound_webhooks_last_24h=inbound_webhooks_last_24h,
    )


async def collect_stats(db: AsyncSession, *, now: datetime | None = None) -> OperatorStats:
    """Read current aggregate usage counts across the whole deployment."""
    moment = as_utc(now or utc_now())
    recent_cutoff = moment - timedelta(days=_RECENT_DAYS)

    # --- Companies and accounts ------------------------------------------------
    active_companies = await _count(
        db,
        select(func.count())
        .select_from(Company)
        .where(Company.closed_at.is_(None), Company.is_test.is_(False)),
    )
    test_companies = await _count(
        db,
        select(func.count())
        .select_from(Company)
        .where(Company.closed_at.is_(None), Company.is_test.is_(True)),
    )
    verified_companies = await _count(
        db,
        select(func.count())
        .select_from(Company)
        .where(
            Company.closed_at.is_(None),
            Company.is_test.is_(False),
            Company.verified_at.is_not(None),
        ),
    )
    with_books = await _count(
        db,
        select(func.count())
        .select_from(Company)
        .where(
            Company.closed_at.is_(None),
            Company.is_test.is_(False),
            exists().where(
                Journal.company_id == Company.id,
                Transaction.journal_id == Journal.id,
                Transaction.posted_at.is_not(None),
            ),
        ),
    )
    closed_companies = await _count(
        db,
        select(func.count())
        .select_from(Company)
        .where(Company.closed_at.is_not(None), Company.is_test.is_(False)),
    )
    login_methods = await _login_methods(db)
    active_users = login_methods.total

    tiers = await ext.operator_tier_counts(db, active_companies=active_companies, now=moment)
    companies_over_time = await _companies_over_time(db, now=moment)

    # --- Sales documents (invoices and credit notes) ---------------------------
    invoice_rows = (
        await db.execute(
            select(SalesDocument.document_type, SalesDocument.status, func.count())
            .join(Company, Company.id == SalesDocument.company_id)
            .where(Company.is_test.is_(False))
            .group_by(SalesDocument.document_type, SalesDocument.status)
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
        .join(Company, Company.id == SalesDocument.company_id)
        .where(
            Company.is_test.is_(False),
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
        select(func.count())
        .select_from(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Company, Company.id == Journal.company_id)
        .where(Transaction.posted_at.is_not(None), Company.is_test.is_(False)),
    )
    bilag = await _count(
        db,
        select(func.count())
        .select_from(Attachment)
        .join(Company, Company.id == Attachment.company_id)
        .where(Company.is_test.is_(False)),
    )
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

    ki_analyse = await ext.operator_ki_analysis_stats(db, now=moment)
    open_banking_stats = await _open_banking_stats(db, now=moment)

    # --- Bug report & error resolution times -----------------------------------
    bug_rows = (
        await db.execute(
            select(Feedback.created_at, Feedback.resolved_at).where(
                Feedback.kind == FeedbackKind.BUG,
                Feedback.status == FeedbackStatus.DONE,
                Feedback.resolved_at.is_not(None),
            )
        )
    ).all()
    bug_durations = [
        max(0.0, (as_utc(resolved) - as_utc(created)).total_seconds())
        for created, resolved in bug_rows
        if created is not None and resolved is not None
    ]
    bug_reports_resolved = len(bug_durations)
    bug_reports_avg = (
        round(sum(bug_durations) / bug_reports_resolved, 1) if bug_reports_resolved > 0 else None
    )

    err_rows = (
        await db.execute(
            select(ServerError.first_seen_at, ServerError.resolved_at).where(
                ServerError.resolved_at.is_not(None)
            )
        )
    ).all()
    err_durations = [
        max(0.0, (as_utc(resolved) - as_utc(first_seen)).total_seconds())
        for first_seen, resolved in err_rows
        if first_seen is not None and resolved is not None
    ]
    errors_resolved_count = len(err_durations)
    errors_avg = (
        round(sum(err_durations) / errors_resolved_count, 1) if errors_resolved_count > 0 else None
    )

    return OperatorStats(
        generated_at=moment,
        companies=CompanyStats(
            active=active_companies,
            verified=verified_companies,
            with_books=with_books,
            closed=closed_companies,
            users=active_users,
            test=test_companies,
        ),
        companies_over_time=companies_over_time,
        tiers=tiers,
        login_methods=login_methods,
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
        resolution=ResolutionStats(
            bug_reports_resolved=bug_reports_resolved,
            bug_reports_avg_resolve_seconds=bug_reports_avg,
            errors_resolved=errors_resolved_count,
            errors_avg_resolve_seconds=errors_avg,
        ),
        open_banking=open_banking_stats,
    )
