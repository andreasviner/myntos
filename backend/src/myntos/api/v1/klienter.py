"""Multi-client overview endpoint for accountants, auditors, and multi-company owners.

User-level and cross-company by design: it lists only the active companies where
the signed-in person holds a :class:`~myntos.domain.identity.models.CompanyMembership`.
It therefore declares no agent-key scope: an agent key is strictly bound to one
company and may never see or enumerate any other set of books
(docs/company-isolation.md, docs/agents-and-api.md rule 4).
"""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from myntos.api.deps import CurrentSession, CurrentUser, DbSession
from myntos.core.clock import as_utc
from myntos.core.security import is_portal_origin
from myntos.domain.identity.errors import PermissionDeniedError
from myntos.domain.klienter import service as klienter_service

router = APIRouter(tags=["klienter"])


class ClientDeadlineResponse(BaseModel):
    title: str
    due_date: date
    overdue: bool
    kind: str


class ClientOverviewRowResponse(BaseModel):
    company_id: int
    name: str
    orgnr: str | None
    organisation_form: str | None
    role: str
    verified: bool
    system_user_approved: bool
    is_test: bool = False
    next_deadline: ClientDeadlineResponse | None
    overdue_deadlines_count: int
    unbooked_incoming_count: int
    open_receivables_count: int
    overdue_receivables_count: int
    open_payables_count: int
    overdue_payables_count: int
    last_voucher_date: date | None
    locked_through: str | None
    has_logo: bool = False
    logo_version: str | None = None
    psd2_connected_accounts: int = 0
    psd2_consent_status: str | None = None
    psd2_consent_expires_at: datetime | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_pending_payments_count: int = 0
    direct_bank_accounts: int = 0
    direct_bank_last_synced_at: datetime | None = None


class ClientOverviewSummaryResponse(BaseModel):
    company_count: int
    overdue_deadlines_total: int
    unbooked_incoming_total: int
    unverified_companies_count: int
    open_receivables_total: int
    overdue_receivables_total: int
    open_payables_total: int
    overdue_payables_total: int


class ClientOverviewResponse(BaseModel):
    today: date
    summary: ClientOverviewSummaryResponse
    clients: list[ClientOverviewRowResponse]


@router.get("/klienter")
async def list_clients(
    request: Request,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
    sok: str | None = Query(
        default=None,
        max_length=120,
        description="Optional filter on company name, orgnr, or organisation form.",
    ),
) -> ClientOverviewResponse:
    """Multi-client portfolio overview («Klientoversikt» on /klienter/).

    Returns one operational summary row per open company where the signed-in
    user holds an active ``CompanyMembership``, including role, Altinn
    verification and systembruker status, nearest statutory deadline, overdue
    deadline count, unbooked incoming documents (Peppol EHF and email), open
    and overdue customer receivables and supplier payables, latest posted
    voucher date, latest locked period month in the current year, and live PSD2
    bank connection status (connected account count, highest-priority consent
    health, earliest active consent expiry, latest sync timestamp, and pending
    BankID payment count).

    Pass ``?sok=`` to narrow the list (and its ``summary`` totals) by name,
    organisation number, or organisation form. Closed companies and companies
    belonging to other users are never included.

    Requires a human login session. Agent keys are strictly scoped to one
    company and always receive 403 ``not_for_agent_keys`` here.
    """
    if is_portal_origin(request):
        raise PermissionDeniedError(
            "klientoversikten må åpnes i Myntos, ikke fra ansatt- eller timelisteportalen."
        )
    overview = await klienter_service.overview_for_user(
        db, user_id=user.id, search=sok, session=session
    )
    return ClientOverviewResponse(
        today=overview.today,
        summary=ClientOverviewSummaryResponse(
            company_count=overview.summary.company_count,
            overdue_deadlines_total=overview.summary.overdue_deadlines_total,
            unbooked_incoming_total=overview.summary.unbooked_incoming_total,
            unverified_companies_count=overview.summary.unverified_companies_count,
            open_receivables_total=overview.summary.open_receivables_total,
            overdue_receivables_total=overview.summary.overdue_receivables_total,
            open_payables_total=overview.summary.open_payables_total,
            overdue_payables_total=overview.summary.overdue_payables_total,
        ),
        clients=[
            ClientOverviewRowResponse(
                company_id=row.company_id,
                name=row.name,
                orgnr=row.orgnr,
                organisation_form=row.organisation_form,
                role=row.role.value,
                verified=row.verified,
                system_user_approved=row.system_user_approved,
                is_test=row.is_test,
                next_deadline=(
                    ClientDeadlineResponse(
                        title=row.next_deadline.title,
                        due_date=row.next_deadline.due_date,
                        overdue=row.next_deadline.overdue,
                        kind=row.next_deadline.kind,
                    )
                    if row.next_deadline is not None
                    else None
                ),
                overdue_deadlines_count=row.overdue_deadlines_count,
                unbooked_incoming_count=row.unbooked_incoming_count,
                open_receivables_count=row.open_receivables_count,
                overdue_receivables_count=row.overdue_receivables_count,
                open_payables_count=row.open_payables_count,
                overdue_payables_count=row.overdue_payables_count,
                last_voucher_date=row.last_voucher_date,
                locked_through=row.locked_through,
                has_logo=row.has_logo,
                logo_version=row.logo_version,
                psd2_connected_accounts=row.psd2_connected_accounts,
                psd2_consent_status=row.psd2_consent_status,
                psd2_consent_expires_at=(
                    as_utc(row.psd2_consent_expires_at)
                    if row.psd2_consent_expires_at is not None
                    else None
                ),
                psd2_last_synced_at=(
                    as_utc(row.psd2_last_synced_at) if row.psd2_last_synced_at is not None else None
                ),
                psd2_pending_payments_count=row.psd2_pending_payments_count,
                direct_bank_accounts=row.direct_bank_accounts,
                direct_bank_last_synced_at=row.direct_bank_last_synced_at,
            )
            for row in overview.clients
        ],
    )
