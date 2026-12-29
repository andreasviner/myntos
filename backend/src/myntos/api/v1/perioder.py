"""Monthly period locking (periodelås) and chronological audit log (hendelseslogg).

``GET  /companies/{company_id}/periodelas``
    Monthly lock status for one financial year plus lock/unlock history.
``POST /companies/{company_id}/periodelas/laas``
    Lock a single open calendar month.
``POST /companies/{company_id}/periodelas/laas-til``
    Lock every open month from January up to and including a selected month.
``POST /companies/{company_id}/periodelas/laas-opp``
    Unlock a locked month with a mandatory written reason.
``GET  /companies/{company_id}/hendelseslogg``
    Paginated, filterable chronological audit trail for the company.
``GET  /companies/{company_id}/hendelseslogg/csv``
    Norwegian Excel-compatible CSV export of the filtered audit trail.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_post
from myntos.api.files import file_response
from myntos.core.formatting import filename_orgnr
from myntos.domain.audit import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    AuditCategory,
    list_events,
    render_audit_csv,
)
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.ledger import period_locks
from myntos.domain.webhooks import service as webhook_service

router = APIRouter(tags=["perioder"])
_MAX_PG_INT32 = 2_147_483_647


# --- Period lock schemas ------------------------------------------------------------


class MonthLockStatusResponse(BaseModel):
    year: int
    month: int
    period: str
    locked: bool
    locked_at: datetime | None
    locked_by_name: str | None
    unlocked_at: datetime | None
    unlocked_by_name: str | None
    last_reason: str | None
    voucher_count: int


class PeriodLockEventResponse(BaseModel):
    id: int
    year: int
    month: int
    period: str
    action: str
    occurred_at: datetime
    actor_name: str | None
    reason: str | None


class PeriodLockOverviewResponse(BaseModel):
    company_id: int
    year: int
    year_closed: bool
    available_years: list[int]
    months: list[MonthLockStatusResponse]
    events: list[PeriodLockEventResponse]


class LockMonthRequest(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    maaned: int = Field(ge=1, le=12)
    notat: str | None = Field(default=None, max_length=period_locks.MAX_REASON_LENGTH)


class LockUpToRequest(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    til_og_med_maaned: int = Field(ge=1, le=12)
    notat: str | None = Field(default=None, max_length=period_locks.MAX_REASON_LENGTH)


class UnlockMonthRequest(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    maaned: int = Field(ge=1, le=12)
    begrunnelse: str = Field(min_length=1, max_length=period_locks.MAX_REASON_LENGTH)


class LockActionResponse(BaseModel):
    company_id: int
    year: int
    locked_periods: list[str]
    overview: PeriodLockOverviewResponse


class UnlockActionResponse(BaseModel):
    company_id: int
    year: int
    unlocked_period: str
    overview: PeriodLockOverviewResponse


def _overview_response(
    company_id: int, data: period_locks.PeriodLockOverview
) -> PeriodLockOverviewResponse:
    return PeriodLockOverviewResponse(
        company_id=company_id,
        year=data.year,
        year_closed=data.year_closed,
        available_years=data.available_years,
        months=[
            MonthLockStatusResponse(
                year=m.year,
                month=m.month,
                period=m.period,
                locked=m.locked,
                locked_at=m.locked_at,
                locked_by_name=m.locked_by_name,
                unlocked_at=m.unlocked_at,
                unlocked_by_name=m.unlocked_by_name,
                last_reason=m.last_reason,
                voucher_count=m.voucher_count,
            )
            for m in data.months
        ],
        events=[
            PeriodLockEventResponse(
                id=e.id,
                year=e.year,
                month=e.month,
                period=e.period,
                action=e.action,
                occurred_at=e.occurred_at,
                actor_name=e.actor_name,
                reason=e.reason,
            )
            for e in data.events
        ],
    )


# --- Audit log schemas --------------------------------------------------------------


class AuditEntryResponse(BaseModel):
    id: str
    occurred_at: datetime
    category: AuditCategory
    action: str
    reference: str | None
    summary: str
    reason: str | None
    actor_name: str | None
    via_agent_key: str | None


class AuditLogResponse(BaseModel):
    company_id: int
    total: int
    limit: int
    offset: int
    fra: date | None
    til: date | None
    category: AuditCategory | None
    entries: list[AuditEntryResponse]


# --- Period lock routes -------------------------------------------------------------


@router.get("/companies/{company_id}/periodelas", openapi_extra=KEY_READ)
async def get_period_locks(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> PeriodLockOverviewResponse:
    """Monthly period lock status for one financial year, plus lock and unlock history.

    Returns all twelve months of the requested ``aar`` (defaulting to the latest
    financial year in the books), showing whether each month is currently locked,
    who locked or last unlocked it, how many posted vouchers sit in the month,
    and the immutable audit trail of lock and unlock events for that year.

    Needs ``ledger:read`` (every company role). Agent keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    found = await period_locks.overview(db, company=context.company, year=aar)
    return _overview_response(context.company.id, found)


@router.post(
    "/companies/{company_id}/periodelas/laas",
    openapi_extra=key_post("låse en regnskapsperiode"),
)
async def lock_period(
    payload: LockMonthRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> LockActionResponse:
    """Lock a single calendar month so no voucher or reversal can be dated inside it.

    Once locked, every posting and reversal route refuses entries dated in the
    locked month with HTTP 409 ``period_locked`` until an administrator or owner
    explicitly unlocks it with a written reason.

    Needs ``ledger:close`` (owner or administrator). Agent keys need ``post``
    (or approval on ``post``).
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    row = await period_locks.lock_month(
        db,
        company=context.company,
        year=payload.aar,
        month=payload.maaned,
        user_id=user.id,
        note=payload.notat,
    )
    found = await period_locks.overview(db, company=context.company, year=payload.aar)
    period_label = f"{row.year:04d}-{row.month:02d}"
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="periodelas.endret",
        resource_type="period_lock",
        resource_id=period_label,
    )
    return LockActionResponse(
        company_id=context.company.id,
        year=payload.aar,
        locked_periods=[period_label],
        overview=_overview_response(context.company.id, found),
    )


@router.post(
    "/companies/{company_id}/periodelas/laas-til",
    openapi_extra=key_post("låse regnskapsperioder til og med en måned"),
)
async def lock_periods_up_to(
    payload: LockUpToRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> LockActionResponse:
    """Lock every open month from January up to and including ``til_og_med_maaned``.

    Convenience action after filing an MVA termin or finishing monthly bank
    reconciliation. Months that are already locked remain untouched without
    writing duplicate events; returns HTTP 409 ``period_lock_conflict`` if every
    month up to the selected month is already locked.

    Needs ``ledger:close`` (owner or administrator). Agent keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    rows = await period_locks.lock_up_to(
        db,
        company=context.company,
        year=payload.aar,
        through_month=payload.til_og_med_maaned,
        user_id=user.id,
        note=payload.notat,
    )
    found = await period_locks.overview(db, company=context.company, year=payload.aar)
    locked = [f"{r.year:04d}-{r.month:02d}" for r in rows]
    for period_label in locked:
        await webhook_service.schedule_event(
            db,
            request,
            background,
            company_id=context.company.id,
            event_type="periodelas.endret",
            resource_type="period_lock",
            resource_id=period_label,
        )
    return LockActionResponse(
        company_id=context.company.id,
        year=payload.aar,
        locked_periods=locked,
        overview=_overview_response(context.company.id, found),
    )


@router.post(
    "/companies/{company_id}/periodelas/laas-opp",
    openapi_extra=key_post("låse opp en låst regnskapsperiode"),
)
async def unlock_period(
    payload: UnlockMonthRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> UnlockActionResponse:
    """Unlock a locked month and record the mandatory written reason permanently.

    ``begrunnelse`` must be non-empty text explaining why the locked period is
    being reopened. The reason and actor are recorded immutably in the period
    lock history and surfaced in the company's event log (hendelseslogg).

    Needs ``ledger:close`` (owner or administrator). Agent keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    row = await period_locks.unlock_month(
        db,
        company=context.company,
        year=payload.aar,
        month=payload.maaned,
        reason=payload.begrunnelse,
        user_id=user.id,
    )
    found = await period_locks.overview(db, company=context.company, year=payload.aar)
    period_label = f"{row.year:04d}-{row.month:02d}"
    await webhook_service.schedule_event(
        db,
        request,
        background,
        company_id=context.company.id,
        event_type="periodelas.endret",
        resource_type="period_lock",
        resource_id=period_label,
    )
    return UnlockActionResponse(
        company_id=context.company.id,
        year=payload.aar,
        unlocked_period=period_label,
        overview=_overview_response(context.company.id, found),
    )


# --- Audit / event log routes -------------------------------------------------------


@router.get("/companies/{company_id}/hendelseslogg", openapi_extra=KEY_READ)
async def get_audit_log(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    type: Annotated[AuditCategory | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> AuditLogResponse:
    """Chronological event and audit log (hendelseslogg) for one company.

    Combines posted vouchers and reversals (``bilag``), monthly period locks and
    unlocks (``periodelas``), financial year closures and reopenings
    (``arsavslutning``), statutory filings (``innsending``), and, for signed-in
    human sessions only, company access events (``tilgang``).

    Filter by Norwegian calendar dates ``fra`` and ``til`` and optional category
    ``type``. Agent keys never receive ``tilgang`` events (access management is
    out of bounds for keys). Needs ``ledger:read``; agent keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    is_human = context.agent_key is None
    page = await list_events(
        db,
        company=context.company,
        fra=fra,
        til=til,
        category=type,
        include_members=is_human
        and has_permission(context.membership.role, Permission.MEMBER_READ),
        include_invitations=is_human
        and has_permission(context.membership.role, Permission.MEMBER_MANAGE),
        limit=limit,
        offset=offset,
    )
    return AuditLogResponse(
        company_id=context.company.id,
        total=page.total,
        limit=page.limit,
        offset=page.offset,
        fra=page.fra,
        til=page.til,
        category=page.category,
        entries=[
            AuditEntryResponse(
                id=entry.id,
                occurred_at=entry.occurred_at,
                category=entry.category,
                action=entry.action,
                reference=entry.reference,
                summary=entry.summary,
                reason=entry.reason,
                actor_name=entry.actor_name,
                via_agent_key=entry.via_agent_key,
            )
            for entry in page.entries
        ],
    )


@router.get("/companies/{company_id}/hendelseslogg/csv", openapi_extra=KEY_READ)
async def download_audit_log_csv(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    type: Annotated[AuditCategory | None, Query()] = None,
) -> Response:
    """Download the filtered chronological event log as Norwegian Excel CSV.

    Encoded as UTF-8 with BOM, semicolon delimiter and CRLF line endings with
    spreadsheet formula-injection protection on free-text columns. Uses the same
    ``fra``, ``til`` and ``type`` filters as ``GET .../hendelseslogg``.

    Needs ``ledger:read``; agent keys need ``read`` (and never receive
    ``tilgang`` events).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    is_human = context.agent_key is None
    page = await list_events(
        db,
        company=context.company,
        fra=fra,
        til=til,
        category=type,
        include_members=is_human
        and has_permission(context.membership.role, Permission.MEMBER_READ),
        include_invitations=is_human
        and has_permission(context.membership.role, Permission.MEMBER_MANAGE),
        limit=None,
        offset=0,
    )
    content = render_audit_csv(
        context.company,
        page.entries,
        fra=page.fra,
        til=page.til,
        category=page.category,
    )
    suffix_parts = [filename_orgnr(context.company.orgnr, company_id=context.company.id)]
    if type is not None:
        suffix_parts.append(type.value)
    if fra is not None:
        suffix_parts.append(fra.isoformat())
    if til is not None:
        suffix_parts.append(til.isoformat())
    filename = f"hendelseslogg-{'-'.join(suffix_parts)}.csv"
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename=filename,
        disposition="attachment",
        fallback="hendelseslogg.csv",
    )
