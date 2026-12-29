"""Domain service for CRM contacts, sales pipeline deals, and follow-up activities.

Nothing here commits; the HTTP request owns the database transaction.
All monetary calculations use exact :class:`~decimal.Decimal` arithmetic.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today, utc_now
from myntos.domain._sql import ilike_pattern
from myntos.domain.crm.errors import (
    CrmActivityNotFoundError,
    CrmContactNotFoundError,
    CrmDealNotFoundError,
    InvalidCrmDataError,
)
from myntos.domain.crm.models import (
    DEAL_STAGE_ORDER,
    OPEN_DEAL_STAGES,
    VALID_ACTIVITY_KINDS,
    VALID_DEAL_STAGES,
    CrmActivity,
    CrmDeal,
    DealStage,
    PartyContact,
)
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company, Party
from myntos.domain.ledger.parties import get_party
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.tilbud.errors import QuoteNotFoundError
from myntos.domain.tilbud.models import Quote


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()

HUNDRED = Decimal("100")
_MAX_PG_INT32: Final = 2_147_483_647


def _is_valid_pg_int32(value: int) -> bool:
    return 1 <= value <= _MAX_PG_INT32


async def _lock_open_company(db: AsyncSession, company: Company) -> int:
    """Lock an active (non-closed) ``Company`` row ``FOR NO KEY UPDATE``, or raise 404."""
    company_id = company.id
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return company_id


#: Default win probability (%) per sales pipeline stage.
DEFAULT_STAGE_PROBABILITIES: dict[str, int] = {
    DealStage.NY.value: 20,
    DealStage.KONTAKTET.value: 35,
    DealStage.TILBUD_SENDT.value: 50,
    DealStage.FORHANDLING.value: 75,
    DealStage.VUNNET.value: 100,
    DealStage.TAPT.value: 0,
}


@dataclass(frozen=True)
class PipelineStageSummary:
    """Aggregated deal count, gross value, and weighted NOK forecast for one stage."""

    stage: str
    deal_count: int
    total_value_nok: Decimal
    weighted_value_nok: Decimal


@dataclass(frozen=True)
class PipelineSummary:
    """Company-wide CRM sales pipeline forecast and follow-up overview."""

    company_id: int
    stages: list[PipelineStageSummary]
    open_deal_count: int
    open_pipeline_value_nok: Decimal
    open_weighted_value_nok: Decimal
    won_deal_count: int
    won_value_nok: Decimal
    lost_deal_count: int
    win_rate_percent: Decimal | None
    overdue_activities_count: int
    upcoming_activities_count: int


# --- Helpers -------------------------------------------------------------------------


def weighted_deal_value(value_nok: Decimal, probability_percent: int) -> Decimal:
    """Compute exact Decimal probability-weighted deal value in NOK."""
    return quantize_money(value_nok * Decimal(probability_percent) / HUNDRED)


def _check_money(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidCrmDataError(f"{field} må være et gyldig beløp")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidCrmDataError("verdien er for stort")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidCrmDataError(f"{field} kan ha maks to desimaler (øre)")
    if value < ZERO:
        raise InvalidCrmDataError(f"{field} kan ikke være negativt")
    if value > _MAX_MONEY_AMOUNT:
        raise InvalidCrmDataError("verdien er for stort")
    return quantize_money(value)


def _clean_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise InvalidCrmDataError(f"teksten kan være maks {max_len} tegn")
    return cleaned


async def _get_contact(
    db: AsyncSession,
    *,
    company: Company,
    contact_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> PartyContact:
    if not _is_valid_pg_int32(contact_id):
        raise CrmContactNotFoundError("finner ikke kontaktpersonen")
    stmt = (
        select(PartyContact)
        .options(selectinload(PartyContact.party))
        .where(PartyContact.id == contact_id, PartyContact.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    contact = await db.scalar(stmt)
    if contact is None:
        raise CrmContactNotFoundError("finner ikke kontaktpersonen")
    return contact


async def _get_deal(
    db: AsyncSession,
    *,
    company: Company,
    deal_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> CrmDeal:
    if not _is_valid_pg_int32(deal_id):
        raise CrmDealNotFoundError("finner ikke salgsmuligheten")
    stmt = (
        select(CrmDeal)
        .options(
            selectinload(CrmDeal.party),
            selectinload(CrmDeal.contact),
            selectinload(CrmDeal.quote),
        )
        .where(CrmDeal.id == deal_id, CrmDeal.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    deal = await db.scalar(stmt)
    if deal is None:
        raise CrmDealNotFoundError("finner ikke salgsmuligheten")
    return deal


async def _get_activity(
    db: AsyncSession,
    *,
    company: Company,
    activity_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> CrmActivity:
    if not _is_valid_pg_int32(activity_id):
        raise CrmActivityNotFoundError("finner ikke aktiviteten")
    stmt = (
        select(CrmActivity)
        .options(selectinload(CrmActivity.party), selectinload(CrmActivity.deal))
        .where(CrmActivity.id == activity_id, CrmActivity.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    act = await db.scalar(stmt)
    if act is None:
        raise CrmActivityNotFoundError("finner ikke aktiviteten")
    return act


async def _get_quote(db: AsyncSession, *, company: Company, quote_id: int) -> Quote:
    if not _is_valid_pg_int32(quote_id):
        raise QuoteNotFoundError("finner ikke tilbudet")
    quote = await db.scalar(
        select(Quote).where(Quote.id == quote_id, Quote.company_id == company.id)
    )
    if quote is None:
        raise QuoteNotFoundError("finner ikke tilbudet")
    return quote


# --- Party Contacts ------------------------------------------------------------------


async def list_contacts(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int | None = None,
    search: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[PartyContact]:
    """List contact persons for ``company``, optionally filtered by party or search term."""
    query = (
        select(PartyContact)
        .options(selectinload(PartyContact.party))
        .where(PartyContact.company_id == company.id)
    )
    if party_id is not None:
        if not _is_valid_pg_int32(party_id):
            return []
        query = query.where(PartyContact.party_id == party_id)
    term = _clean_text(search.replace("\x00", "") if search is not None else None, max_len=120)
    if term is not None:
        pattern = ilike_pattern(term)
        query = query.where(
            or_(
                PartyContact.full_name.ilike(pattern, escape="\\"),
                PartyContact.role_title.ilike(pattern, escape="\\"),
                PartyContact.email.ilike(pattern, escape="\\"),
                PartyContact.phone.ilike(pattern, escape="\\"),
            )
        )
    ordered = query.order_by(
        PartyContact.is_primary.desc(), PartyContact.full_name, PartyContact.id
    )
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    rows = await db.scalars(ordered)
    return list(rows)


async def create_contact(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int,
    full_name: str,
    role_title: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    is_primary: bool = False,
    notes: str | None = None,
) -> PartyContact:
    """Create a contact person linked to a party in ``company``."""
    await _lock_open_company(db, company)
    party = await get_party(db, company=company, party_pk=party_id)
    cleaned_name = full_name.strip()
    if not cleaned_name:
        raise InvalidCrmDataError("navn på kontaktperson må oppgis")

    if is_primary:
        await db.execute(
            select(Party.id)
            .where(Party.id == party.id, Party.company_id == company.id)
            .with_for_update(key_share=True)
        )
        others = list(
            await db.scalars(
                select(PartyContact)
                .where(
                    PartyContact.company_id == company.id,
                    PartyContact.party_id == party.id,
                    PartyContact.is_primary.is_(True),
                )
                .execution_options(populate_existing=True)
            )
        )
        for other in others:
            other.is_primary = False

    contact = PartyContact(
        company_id=company.id,
        party_id=party.id,
        full_name=cleaned_name[:160],
        role_title=_clean_text(role_title, max_len=120),
        email=_clean_text(email, max_len=255),
        phone=_clean_text(phone, max_len=40),
        is_primary=is_primary,
        notes=_clean_text(notes, max_len=500),
    )
    db.add(contact)
    await db.flush()
    contact.party = party
    return contact


async def update_contact(
    db: AsyncSession,
    *,
    company: Company,
    contact_id: int,
    full_name: str | _UnsetType = UNSET,
    role_title: str | _UnsetType | None = UNSET,
    email: str | _UnsetType | None = UNSET,
    phone: str | _UnsetType | None = UNSET,
    is_primary: bool | _UnsetType = UNSET,
    notes: str | _UnsetType | None = UNSET,
) -> PartyContact:
    """Update fields on an existing contact person in ``company``."""
    await _lock_open_company(db, company)
    contact = await _get_contact(db, company=company, contact_id=contact_id, for_update=True)
    if not isinstance(full_name, _UnsetType):
        cleaned = full_name.strip()
        if not cleaned:
            raise InvalidCrmDataError("navn på kontaktperson må oppgis")
        contact.full_name = cleaned[:160]
    if not isinstance(role_title, _UnsetType):
        contact.role_title = _clean_text(role_title, max_len=120)
    if not isinstance(email, _UnsetType):
        contact.email = _clean_text(email, max_len=255)
    if not isinstance(phone, _UnsetType):
        contact.phone = _clean_text(phone, max_len=40)
    if not isinstance(notes, _UnsetType):
        contact.notes = _clean_text(notes, max_len=500)
    if not isinstance(is_primary, _UnsetType):
        if is_primary:
            await db.execute(
                select(Party.id)
                .where(Party.id == contact.party_id, Party.company_id == company.id)
                .with_for_update(key_share=True)
            )
            others = list(
                await db.scalars(
                    select(PartyContact)
                    .where(
                        PartyContact.company_id == company.id,
                        PartyContact.party_id == contact.party_id,
                        PartyContact.id != contact.id,
                        PartyContact.is_primary.is_(True),
                    )
                    .execution_options(populate_existing=True)
                )
            )
            for other in others:
                other.is_primary = False
        contact.is_primary = is_primary
    await db.flush()
    return contact


async def delete_contact(db: AsyncSession, *, company: Company, contact_id: int) -> None:
    """Delete a contact person from ``company``."""
    await _lock_open_company(db, company)
    contact = await _get_contact(db, company=company, contact_id=contact_id, populate_existing=True)
    await db.delete(contact)
    await db.flush()


# --- Sales Pipeline Deals ------------------------------------------------------------


async def list_deals(
    db: AsyncSession,
    *,
    company: Company,
    stage: str | None = None,
    party_id: int | None = None,
    search: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[CrmDeal]:
    """List sales pipeline deals for ``company``."""
    query = (
        select(CrmDeal)
        .options(
            selectinload(CrmDeal.party),
            selectinload(CrmDeal.contact),
            selectinload(CrmDeal.quote),
        )
        .where(CrmDeal.company_id == company.id)
    )
    if stage is not None:
        if stage not in VALID_DEAL_STAGES:
            raise InvalidCrmDataError(f"ukjent salgsfase {stage!r}")
        query = query.where(CrmDeal.stage == stage)
    if party_id is not None:
        if not _is_valid_pg_int32(party_id):
            return []
        query = query.where(CrmDeal.party_id == party_id)
    term = _clean_text(search.replace("\x00", "") if search is not None else None, max_len=120)
    if term is not None:
        pattern = ilike_pattern(term)
        query = query.where(
            or_(
                CrmDeal.title.ilike(pattern, escape="\\"),
                CrmDeal.notes.ilike(pattern, escape="\\"),
            )
        )
    ordered = query.order_by(CrmDeal.updated_at.desc(), CrmDeal.id.desc())
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    rows = await db.scalars(ordered)
    return list(rows)


async def get_deal(db: AsyncSession, *, company: Company, deal_id: int) -> CrmDeal:
    """Fetch one CRM deal strictly scoped to ``company``."""
    return await _get_deal(db, company=company, deal_id=deal_id)


async def create_deal(
    db: AsyncSession,
    *,
    company: Company,
    title: str,
    stage: str = DealStage.NY.value,
    value_nok: Decimal = ZERO,
    probability_percent: int | None = None,
    expected_close_date: date | None = None,
    party_id: int | None = None,
    contact_id: int | None = None,
    quote_id: int | None = None,
    owner_user_id: int | None = None,
    lost_reason: str | None = None,
    notes: str | None = None,
) -> CrmDeal:
    """Create a sales pipeline deal in ``company``."""
    await _lock_open_company(db, company)
    cleaned_title = title.strip()
    if not cleaned_title:
        raise InvalidCrmDataError("tittel på salgsmulighet må oppgis")
    if stage not in VALID_DEAL_STAGES:
        raise InvalidCrmDataError(f"ukjent salgsfase {stage!r}")
    checked_value = _check_money(value_nok, field="Verdi")

    if probability_percent is None:
        prob = DEFAULT_STAGE_PROBABILITIES[stage]
    else:
        if not 0 <= probability_percent <= 100:
            raise InvalidCrmDataError("sannsynlighet må være mellom 0 og 100 %")
        prob = probability_percent

    party: Party | None = None
    if party_id is not None:
        party = await get_party(db, company=company, party_pk=party_id)

    contact: PartyContact | None = None
    if contact_id is not None:
        contact = await _get_contact(db, company=company, contact_id=contact_id)
        if party is not None and contact.party_id != party.id:
            raise InvalidCrmDataError("kontaktpersonen tilhører ikke valgt kunde eller leverandør")
        if party is None:
            party = contact.party

    quote: Quote | None = None
    if quote_id is not None:
        quote = await _get_quote(db, company=company, quote_id=quote_id)

    now = utc_now()
    deal = CrmDeal(
        company_id=company.id,
        party_id=party.id if party is not None else None,
        contact_id=contact.id if contact is not None else None,
        title=cleaned_title[:200],
        stage=stage,
        value_nok=checked_value,
        probability_percent=prob,
        expected_close_date=expected_close_date,
        quote_id=quote.id if quote is not None else None,
        owner_user_id=owner_user_id,
        lost_reason=_clean_text(lost_reason, max_len=500),
        notes=_clean_text(notes, max_len=2000),
        created_at=now,
        updated_at=now,
    )
    db.add(deal)
    await db.flush()
    deal.party = party
    deal.contact = contact
    deal.quote = quote
    return deal


async def update_deal(
    db: AsyncSession,
    *,
    company: Company,
    deal_id: int,
    title: str | _UnsetType = UNSET,
    stage: str | _UnsetType = UNSET,
    value_nok: Decimal | _UnsetType = UNSET,
    probability_percent: int | _UnsetType = UNSET,
    expected_close_date: date | _UnsetType | None = UNSET,
    party_id: int | _UnsetType | None = UNSET,
    contact_id: int | _UnsetType | None = UNSET,
    quote_id: int | _UnsetType | None = UNSET,
    lost_reason: str | _UnsetType | None = UNSET,
    notes: str | _UnsetType | None = UNSET,
) -> CrmDeal:
    """Update fields or stage on an existing CRM deal."""
    await _lock_open_company(db, company)
    deal = await _get_deal(db, company=company, deal_id=deal_id, for_update=True)

    if not isinstance(title, _UnsetType):
        cleaned = title.strip()
        if not cleaned:
            raise InvalidCrmDataError("tittel på salgsmulighet må oppgis")
        deal.title = cleaned[:200]
    if not isinstance(value_nok, _UnsetType):
        deal.value_nok = _check_money(value_nok, field="Verdi")
    if not isinstance(stage, _UnsetType):
        if stage not in VALID_DEAL_STAGES:
            raise InvalidCrmDataError(f"ukjent salgsfase {stage!r}")
        previous_stage = deal.stage
        deal.stage = stage
        if isinstance(probability_percent, _UnsetType):
            if stage == DealStage.VUNNET.value:
                deal.probability_percent = DEFAULT_STAGE_PROBABILITIES[DealStage.VUNNET.value]
            elif stage == DealStage.TAPT.value:
                deal.probability_percent = DEFAULT_STAGE_PROBABILITIES[DealStage.TAPT.value]
            elif previous_stage in (DealStage.VUNNET.value, DealStage.TAPT.value):
                # Reopening a won/lost deal resets probability to the target
                # open stage's default instead of leaving 100 % or 0 % in the
                # weighted pipeline forecast.
                deal.probability_percent = DEFAULT_STAGE_PROBABILITIES[stage]
    if not isinstance(probability_percent, _UnsetType):
        if not 0 <= probability_percent <= 100:
            raise InvalidCrmDataError("sannsynlighet må være mellom 0 og 100 %")
        deal.probability_percent = probability_percent
    if not isinstance(expected_close_date, _UnsetType):
        deal.expected_close_date = expected_close_date
    if not isinstance(party_id, _UnsetType):
        if party_id is None:
            deal.party_id = None
            deal.party = None
        else:
            party = await get_party(db, company=company, party_pk=party_id)
            deal.party_id = party.id
            deal.party = party
    if not isinstance(contact_id, _UnsetType):
        if contact_id is None:
            deal.contact_id = None
            deal.contact = None
        else:
            contact = await _get_contact(db, company=company, contact_id=contact_id)
            if deal.party_id is not None and contact.party_id != deal.party_id:
                raise InvalidCrmDataError(
                    "kontaktpersonen tilhører ikke valgt kunde eller leverandør"
                )
            deal.contact_id = contact.id
            deal.contact = contact
            if deal.party_id is None:
                deal.party_id = contact.party_id
                deal.party = contact.party
    elif (
        not isinstance(party_id, _UnsetType)
        and deal.contact_id is not None
        and (
            deal.party_id is None
            or (deal.contact is not None and deal.contact.party_id != deal.party_id)
        )
    ):
        # Changing or clearing party_id without updating contact_id must never
        # leave a stale cross-party contact attached to the deal.
        deal.contact_id = None
        deal.contact = None
    if not isinstance(quote_id, _UnsetType):
        if quote_id is None:
            deal.quote_id = None
            deal.quote = None
        else:
            quote = await _get_quote(db, company=company, quote_id=quote_id)
            deal.quote_id = quote.id
            deal.quote = quote
    if not isinstance(lost_reason, _UnsetType):
        deal.lost_reason = _clean_text(lost_reason, max_len=500)
    if not isinstance(notes, _UnsetType):
        deal.notes = _clean_text(notes, max_len=2000)

    deal.updated_at = utc_now()
    await db.flush()
    return deal


async def delete_deal(db: AsyncSession, *, company: Company, deal_id: int) -> None:
    """Delete a CRM deal from ``company``."""
    await _lock_open_company(db, company)
    deal = await _get_deal(db, company=company, deal_id=deal_id, populate_existing=True)
    await db.delete(deal)
    await db.flush()


async def get_pipeline_summary(
    db: AsyncSession, *, company: Company, today: date | None = None
) -> PipelineSummary:
    """Compute per-stage pipeline totals, weighted forecast, win rate, and open tasks."""
    as_of = today or oslo_today()
    deals = list(await db.scalars(select(CrmDeal).where(CrmDeal.company_id == company.id)))
    by_stage: dict[str, list[CrmDeal]] = {st: [] for st in DEAL_STAGE_ORDER}
    for deal in deals:
        by_stage.setdefault(deal.stage, []).append(deal)

    stage_summaries: list[PipelineStageSummary] = []
    open_count = 0
    open_total = ZERO
    open_weighted = ZERO
    won_count = 0
    won_total = ZERO
    lost_count = 0

    for st in DEAL_STAGE_ORDER:
        bucket = by_stage[st]
        gross = quantize_money(sum((d.value_nok for d in bucket), ZERO))
        weighted = quantize_money(
            sum((weighted_deal_value(d.value_nok, d.probability_percent) for d in bucket), ZERO)
        )
        stage_summaries.append(
            PipelineStageSummary(
                stage=st,
                deal_count=len(bucket),
                total_value_nok=gross,
                weighted_value_nok=weighted,
            )
        )
        if st in OPEN_DEAL_STAGES:
            open_count += len(bucket)
            open_total = quantize_money(open_total + gross)
            open_weighted = quantize_money(open_weighted + weighted)
        elif st == DealStage.VUNNET.value:
            won_count = len(bucket)
            won_total = gross
        elif st == DealStage.TAPT.value:
            lost_count = len(bucket)

    closed_total = won_count + lost_count
    win_rate: Decimal | None = None
    if closed_total > 0:
        win_rate = (Decimal(won_count) * HUNDRED / Decimal(closed_total)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )

    open_activities = list(
        await db.scalars(
            select(CrmActivity).where(
                CrmActivity.company_id == company.id,
                CrmActivity.completed.is_(False),
                CrmActivity.due_date.is_not(None),
            )
        )
    )
    overdue = sum(1 for act in open_activities if act.due_date is not None and act.due_date < as_of)
    upcoming = sum(
        1 for act in open_activities if act.due_date is not None and act.due_date >= as_of
    )

    return PipelineSummary(
        company_id=company.id,
        stages=stage_summaries,
        open_deal_count=open_count,
        open_pipeline_value_nok=open_total,
        open_weighted_value_nok=open_weighted,
        won_deal_count=won_count,
        won_value_nok=won_total,
        lost_deal_count=lost_count,
        win_rate_percent=win_rate,
        overdue_activities_count=overdue,
        upcoming_activities_count=upcoming,
    )


# --- CRM Activities & Follow-ups -----------------------------------------------------


async def list_activities(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int | None = None,
    deal_id: int | None = None,
    activity_kind: str | None = None,
    completed: bool | None = None,
    upcoming_only: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> list[CrmActivity]:
    """List CRM activities and follow-up tasks for ``company``."""
    query = (
        select(CrmActivity)
        .options(selectinload(CrmActivity.party), selectinload(CrmActivity.deal))
        .where(CrmActivity.company_id == company.id)
    )
    if party_id is not None:
        if not _is_valid_pg_int32(party_id):
            return []
        query = query.where(CrmActivity.party_id == party_id)
    if deal_id is not None:
        if not _is_valid_pg_int32(deal_id):
            return []
        query = query.where(CrmActivity.deal_id == deal_id)
    if activity_kind is not None:
        if activity_kind not in VALID_ACTIVITY_KINDS:
            raise InvalidCrmDataError(f"ukjent aktivitetstype {activity_kind!r}")
        query = query.where(CrmActivity.activity_kind == activity_kind)
    if upcoming_only:
        query = query.where(
            CrmActivity.completed.is_(False), CrmActivity.due_date.is_not(None)
        ).order_by(CrmActivity.due_date.asc(), CrmActivity.id.asc())
    else:
        if completed is not None:
            query = query.where(CrmActivity.completed.is_(completed))
        query = query.order_by(
            CrmActivity.completed.asc(),
            CrmActivity.due_date.asc().nulls_last(),
            CrmActivity.created_at.desc(),
            CrmActivity.id.desc(),
        )
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    return list(await db.scalars(query))


async def create_activity(
    db: AsyncSession,
    *,
    company: Company,
    activity_kind: str,
    subject: str,
    body: str | None = None,
    party_id: int | None = None,
    deal_id: int | None = None,
    due_date: date | None = None,
    completed: bool = False,
    created_by_user_id: int | None = None,
) -> CrmActivity:
    """Log an activity or create a follow-up task in ``company``."""
    await _lock_open_company(db, company)
    if activity_kind not in VALID_ACTIVITY_KINDS:
        raise InvalidCrmDataError(f"ukjent aktivitetstype {activity_kind!r}")
    cleaned_subject = subject.strip()
    if not cleaned_subject:
        raise InvalidCrmDataError("emne må oppgis")

    party: Party | None = None
    if party_id is not None:
        party = await get_party(db, company=company, party_pk=party_id)

    deal: CrmDeal | None = None
    if deal_id is not None:
        deal = await _get_deal(db, company=company, deal_id=deal_id)
        if party is None and deal.party is not None:
            party = deal.party

    act = CrmActivity(
        company_id=company.id,
        party_id=party.id if party is not None else None,
        deal_id=deal.id if deal is not None else None,
        activity_kind=activity_kind,
        subject=cleaned_subject[:200],
        body=_clean_text(body, max_len=2000),
        due_date=due_date,
        completed=completed,
        completed_at=utc_now() if completed else None,
        created_by_user_id=created_by_user_id,
    )
    db.add(act)
    await db.flush()
    act.party = party
    act.deal = deal
    return act


async def update_activity(
    db: AsyncSession,
    *,
    company: Company,
    activity_id: int,
    activity_kind: str | _UnsetType = UNSET,
    subject: str | _UnsetType = UNSET,
    body: str | _UnsetType | None = UNSET,
    due_date: date | _UnsetType | None = UNSET,
    completed: bool | _UnsetType = UNSET,
) -> CrmActivity:
    """Update an existing CRM activity or toggle its completion status."""
    await _lock_open_company(db, company)
    act = await _get_activity(db, company=company, activity_id=activity_id, for_update=True)
    if not isinstance(activity_kind, _UnsetType):
        if activity_kind not in VALID_ACTIVITY_KINDS:
            raise InvalidCrmDataError(f"ukjent aktivitetstype {activity_kind!r}")
        act.activity_kind = activity_kind
    if not isinstance(subject, _UnsetType):
        cleaned = subject.strip()
        if not cleaned:
            raise InvalidCrmDataError("emne må oppgis")
        act.subject = cleaned[:200]
    if not isinstance(body, _UnsetType):
        act.body = _clean_text(body, max_len=2000)
    if not isinstance(due_date, _UnsetType):
        act.due_date = due_date
    if not isinstance(completed, _UnsetType):
        if completed and not act.completed:
            act.completed_at = utc_now()
        elif not completed:
            act.completed_at = None
        act.completed = completed
    await db.flush()
    return act


async def delete_activity(db: AsyncSession, *, company: Company, activity_id: int) -> None:
    """Delete a CRM activity from ``company``."""
    await _lock_open_company(db, company)
    act = await _get_activity(db, company=company, activity_id=activity_id, populate_existing=True)
    await db.delete(act)
    await db.flush()
