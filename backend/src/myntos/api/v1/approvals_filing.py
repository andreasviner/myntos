"""Filing-request validation helpers for agent approval requests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from myntos.api.v1.approvals_schemas import FilingRequest
from myntos.auth import approvals as approvals_auth
from myntos.core.clock import utc_now
from myntos.domain.identity.errors import AlreadyFiledError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalKind,
    AgentApprovalStatus,
    FilingType,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.errors import (
    FiledElsewhereError,
    InvalidPeriodError,
    NotVatRegisteredError,
    PeriodNotOverError,
)
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.skattemelding import service as skattemelding_service
from myntos.skattemelding.errors import SkattemeldingYearNotSupportedError
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

_OSLO = ZoneInfo("Europe/Oslo")


async def mva_filing_request(
    db: AsyncSession, company: Company, payload: FilingRequest
) -> tuple[int, int, str | None, str]:
    """The termin an MVA request names, refused as the MVA page would refuse filing it."""
    require_non_test_company(company, feature="Innsending av MVA-melding til Skatteetaten")
    require_company_orgnr(company, feature="MVA-melding")
    if not company.vat_registered:
        raise NotVatRegisteredError(
            "selskapet er ikke registrert i Merverdiavgiftsregisteret, så det sendes ingen "
            "mva-melding"
        )
    if payload.termin is None:
        raise InvalidPeriodError("si hvilken termin mva-meldingen gjelder")
    setup = await mva_naering.load(db, company)
    chosen = await mva_service.effective_naering_for_year(
        db, company, setup.get(payload.naering), setup, payload.aar
    )
    termin = chosen.termin(payload.aar, payload.termin)
    # NULL is the main melding, which is all a company with one ever has, so
    # a request from before two meldinger existed still means what it meant.
    category = None if chosen.is_main else chosen.category.value
    # Oslo's date, as the MVA page has it: a termin ends at midnight here.
    if not mva_service.is_past(termin, utc_now().astimezone(_OSLO).date()):
        raise PeriodNotOverError(
            f"terminen slutter {termin.end.strftime('%d.%m.%Y')}; meldingen kan sendes fra "
            "dagen etter"
        )
    filings = await mva_service.filings_for(db, company, termin, chosen, setup)
    if mva_service.latest_filed(filings) is not None:
        raise AlreadyFiledError(f"{termin.index}. termin {termin.year} er allerede sendt")
    if mva_service.standing_elsewhere(filings) is not None:
        raise FiledElsewhereError(
            f"{termin.index}. termin {termin.year} er merket som sendt fra et annet program"
        )
    label = f"at du sender mva-meldingen for {termin.index}. termin {termin.year}" + (
        "" if category is None else f" ({chosen.label.lower()})"
    )
    return termin.year, termin.index, category, label


async def skattemelding_filing_request(
    db: AsyncSession, company: Company, payload: FilingRequest
) -> tuple[int, None, None]:
    """The income year a skattemelding request names, refused as the page would refuse it."""
    require_non_test_company(company, feature="Innsending av skattemelding til Skatteetaten")
    require_company_orgnr(company, feature="Skattemelding for næringsdrivende (AS/ENK)")
    year = payload.aar
    skattemelding_service.require_supported(year, company=company)
    if not skattemelding_service.is_over(company, year, utc_now().astimezone(_OSLO).date()):
        first = skattemelding_service.last_day(company, year) + timedelta(days=1)
        raise SkattemeldingYearNotSupportedError(
            f"skattemeldingen for {year} kan sendes fra {first:%d.%m.%Y}"
        )
    filings = await skattemelding_service.filings_for(db, company, year)
    if skattemelding_service.latest_filed(filings) is not None:
        raise AlreadyFiledError(f"skattemeldingen for {year} er allerede sendt")
    return year, None, None


async def _mark_filing_done_if_pending(
    db: AsyncSession,
    approval: AgentApproval,
    *,
    decided_at: datetime | None,
    decided_by_user_id: int | None,
    filing_id: int,
) -> None:
    """Atomically settle a pending filing approval without overwriting concurrent decisions."""
    result_json = json.dumps({"filing_id": filing_id})
    claimed = await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.id == approval.id,
            AgentApproval.company_id == approval.company_id,
            AgentApproval.status == AgentApprovalStatus.PENDING,
        )
        .values(
            status=AgentApprovalStatus.DONE,
            decided_at=decided_at,
            decided_by_user_id=decided_by_user_id,
            result=result_json,
        )
        .execution_options(synchronize_session=False)
    )
    if getattr(claimed, "rowcount", 0) == 1:
        set_committed_value(approval, "status", AgentApprovalStatus.DONE)
        set_committed_value(approval, "decided_at", decided_at)
        set_committed_value(approval, "decided_by_user_id", decided_by_user_id)
        set_committed_value(approval, "result", result_json)
    else:
        await db.refresh(approval)


async def settle_filings(db: AsyncSession, approvals: list[AgentApproval]) -> None:
    """Mark a pending filing request done once the person has filed that period.

    Approving a request to file *is* filing it, on the MVA or Skattemelding page
    with the person's own ID-porten login, so the filing appearing is the answer.
    A period recorded as filed from another program is settled the same way.
    """
    now = utc_now()
    skatt_filed = (
        SkattemeldingStatus.SENDT.value,
        SkattemeldingStatus.HOS_REVISOR.value,
        SkattemeldingStatus.MOTTATT.value,
    )
    mva_filed = (FilingStatus.SENDT.value, FilingStatus.MOTTATT.value)
    for approval in approvals:
        if (
            approval.kind is not AgentApprovalKind.FILING
            or approvals_auth.status_of(approval, now=now) != "pending"
        ):
            continue
        if approval.filing_type == FilingType.SKATTEMELDING.value:
            sent = await db.scalar(
                select(SkattemeldingFiling)
                .where(
                    SkattemeldingFiling.company_id == approval.company_id,
                    SkattemeldingFiling.year == approval.filing_year,
                    SkattemeldingFiling.submitted_at.is_not(None),
                    SkattemeldingFiling.status.in_(skatt_filed),
                )
                .order_by(SkattemeldingFiling.submitted_at.desc())
                .limit(1)
            )
            if sent is not None:
                await _mark_filing_done_if_pending(
                    db,
                    approval,
                    decided_at=sent.submitted_at,
                    decided_by_user_id=sent.submitted_by_user_id,
                    filing_id=sent.id,
                )
            continue
        query = select(MvaFiling).where(
            MvaFiling.company_id == approval.company_id,
            MvaFiling.year == approval.filing_year,
            MvaFiling.period_index == approval.filing_period,
            or_(
                and_(MvaFiling.submitted_at.is_not(None), MvaFiling.status.in_(mva_filed)),
                MvaFiling.status == FilingStatus.ANNET_PROGRAM.value,
            ),
        )
        category = approval.filing_category
        if category is None:
            # Main melding: with one melding any category matches; with two, only main does.
            company = await db.get(Company, approval.company_id)
            if company is not None and (setup := await mva_naering.load(db, company)).is_split:
                category = setup.main.category.value
        if category is not None:
            query = query.where(MvaFiling.category == category)
        filed = await db.scalar(query.order_by(MvaFiling.validated_at.desc()).limit(1))
        if filed is None:
            continue
        await _mark_filing_done_if_pending(
            db,
            approval,
            decided_at=filed.submitted_at or filed.validated_at,
            decided_by_user_id=(
                filed.submitted_by_user_id
                if filed.submitted_at is not None
                else filed.created_by_user_id
            ),
            filing_id=filed.id,
        )
