"""CRM and sales pipeline (CRM og salgspipeline) API endpoints.

Strictly company-scoped through :data:`CurrentCompany`. Manages contact persons
linked to registered customers and suppliers, sales pipeline deals with
probability-weighted NOK forecasts, and follow-up activities/tasks. Commercial
records post nothing to the general ledger.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, model_validator

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.core.clock import as_utc
from myntos.domain.crm import service as crm_service
from myntos.domain.crm.models import CrmActivity, CrmDeal, PartyContact
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["crm"])

_MAX_PG_INT32 = 2_147_483_647
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _reject_control_values(value: Any) -> None:
    if isinstance(value, str):
        if _CTRL_CHARS_RE.search(value):
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_control_values(k)
            _reject_control_values(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_control_values(item)


class _SafeRequestModel(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_control_chars(cls, data: Any) -> Any:
        _reject_control_values(data)
        return data


DealStageLiteral = Literal["ny", "kontaktet", "tilbud_sendt", "forhandling", "vunnet", "tapt"]
ActivityKindLiteral = Literal["samtale", "mote", "epost", "notat", "oppgave"]


# --- Schemas -------------------------------------------------------------------------


class PartyContactResponse(BaseModel):
    id: int
    company_id: int
    party_id: int
    party_name: str
    party_type: str
    full_name: str
    role_title: str | None
    email: str | None
    phone: str | None
    is_primary: bool
    notes: str | None
    created_at: datetime


class CreatePartyContactRequest(_SafeRequestModel):
    party_id: int
    full_name: str = Field(min_length=1, max_length=160)
    role_title: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=40)
    is_primary: bool = False
    notes: str | None = Field(default=None, max_length=500)


class UpdatePartyContactRequest(_SafeRequestModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=160)
    role_title: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=40)
    is_primary: bool | None = None
    notes: str | None = Field(default=None, max_length=500)


class CrmDealResponse(BaseModel):
    id: int
    company_id: int
    party_id: int | None
    party_name: str | None
    contact_id: int | None
    contact_name: str | None
    title: str
    stage: str
    value_nok: Decimal
    probability_percent: int
    weighted_value_nok: Decimal
    expected_close_date: date | None
    quote_id: int | None
    quote_number: str | None
    owner_user_id: int | None
    lost_reason: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class CreateCrmDealRequest(_SafeRequestModel):
    title: str = Field(min_length=1, max_length=200)
    stage: DealStageLiteral = "ny"
    value_nok: Decimal = Field(default=Decimal("0.00"), ge=0)
    probability_percent: int | None = Field(default=None, ge=0, le=100)
    expected_close_date: date | None = None
    party_id: int | None = None
    contact_id: int | None = None
    quote_id: int | None = None
    lost_reason: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)


class UpdateCrmDealRequest(_SafeRequestModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    stage: DealStageLiteral | None = None
    value_nok: Decimal | None = Field(default=None, ge=0)
    probability_percent: int | None = Field(default=None, ge=0, le=100)
    expected_close_date: date | None = None
    party_id: int | None = None
    contact_id: int | None = None
    quote_id: int | None = None
    lost_reason: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)


class PipelineStageSummaryResponse(BaseModel):
    stage: str
    deal_count: int
    total_value_nok: Decimal
    weighted_value_nok: Decimal


class PipelineSummaryResponse(BaseModel):
    company_id: int
    stages: list[PipelineStageSummaryResponse]
    open_deal_count: int
    open_pipeline_value_nok: Decimal
    open_weighted_value_nok: Decimal
    won_deal_count: int
    won_value_nok: Decimal
    lost_deal_count: int
    win_rate_percent: Decimal | None
    overdue_activities_count: int
    upcoming_activities_count: int


class CrmActivityResponse(BaseModel):
    id: int
    company_id: int
    party_id: int | None
    party_name: str | None
    deal_id: int | None
    deal_title: str | None
    activity_kind: str
    subject: str
    body: str | None
    due_date: date | None
    completed: bool
    completed_at: datetime | None
    created_by_user_id: int | None
    created_at: datetime


class CreateCrmActivityRequest(_SafeRequestModel):
    activity_kind: ActivityKindLiteral
    subject: str = Field(min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=2000)
    party_id: int | None = None
    deal_id: int | None = None
    due_date: date | None = None
    completed: bool = False


class UpdateCrmActivityRequest(_SafeRequestModel):
    activity_kind: ActivityKindLiteral | None = None
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=2000)
    due_date: date | None = None
    completed: bool | None = None


# --- Response mappers ----------------------------------------------------------------


def _contact_response(contact: PartyContact) -> PartyContactResponse:
    return PartyContactResponse(
        id=contact.id,
        company_id=contact.company_id,
        party_id=contact.party_id,
        party_name=contact.party.name,
        party_type=contact.party.party_type.value,
        full_name=contact.full_name,
        role_title=contact.role_title,
        email=contact.email,
        phone=contact.phone,
        is_primary=contact.is_primary,
        notes=contact.notes,
        created_at=as_utc(contact.created_at),
    )


def _deal_response(deal: CrmDeal) -> CrmDealResponse:
    return CrmDealResponse(
        id=deal.id,
        company_id=deal.company_id,
        party_id=deal.party_id,
        party_name=deal.party.name if deal.party else None,
        contact_id=deal.contact_id,
        contact_name=deal.contact.full_name if deal.contact else None,
        title=deal.title,
        stage=deal.stage,
        value_nok=deal.value_nok,
        probability_percent=deal.probability_percent,
        weighted_value_nok=crm_service.weighted_deal_value(
            deal.value_nok, deal.probability_percent
        ),
        expected_close_date=deal.expected_close_date,
        quote_id=deal.quote_id,
        quote_number=deal.quote.quote_number if deal.quote else None,
        owner_user_id=deal.owner_user_id,
        lost_reason=deal.lost_reason,
        notes=deal.notes,
        created_at=as_utc(deal.created_at),
        updated_at=as_utc(deal.updated_at),
    )


def _activity_response(act: CrmActivity) -> CrmActivityResponse:
    return CrmActivityResponse(
        id=act.id,
        company_id=act.company_id,
        party_id=act.party_id,
        party_name=act.party.name if act.party else None,
        deal_id=act.deal_id,
        deal_title=act.deal.title if act.deal else None,
        activity_kind=act.activity_kind,
        subject=act.subject,
        body=act.body,
        due_date=act.due_date,
        completed=act.completed,
        completed_at=as_utc(act.completed_at) if act.completed_at else None,
        created_by_user_id=act.created_by_user_id,
        created_at=as_utc(act.created_at),
    )


# --- Routes: Pipeline Summary --------------------------------------------------------


@router.get(
    "/companies/{company_id}/crm/pipeline",
    summary="Sales pipeline stage summary and weighted NOK forecast",
    openapi_extra=KEY_READ,
)
async def get_crm_pipeline_summary(
    context: CurrentCompany,
    db: DbSession,
) -> PipelineSummaryResponse:
    """Return per-stage sales pipeline counts, gross NOK value, and probability-weighted forecast.

    Also reports won/lost totals, win rate percentage, and counts of overdue and
    upcoming open follow-up activities. Posts nothing to the general ledger.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    summary = await crm_service.get_pipeline_summary(db, company=context.company)
    return PipelineSummaryResponse(
        company_id=summary.company_id,
        stages=[
            PipelineStageSummaryResponse(
                stage=st.stage,
                deal_count=st.deal_count,
                total_value_nok=st.total_value_nok,
                weighted_value_nok=st.weighted_value_nok,
            )
            for st in summary.stages
        ],
        open_deal_count=summary.open_deal_count,
        open_pipeline_value_nok=summary.open_pipeline_value_nok,
        open_weighted_value_nok=summary.open_weighted_value_nok,
        won_deal_count=summary.won_deal_count,
        won_value_nok=summary.won_value_nok,
        lost_deal_count=summary.lost_deal_count,
        win_rate_percent=summary.win_rate_percent,
        overdue_activities_count=summary.overdue_activities_count,
        upcoming_activities_count=summary.upcoming_activities_count,
    )


# --- Routes: Contacts ----------------------------------------------------------------


@router.get(
    "/companies/{company_id}/crm/kontakter",
    summary="List CRM contact persons",
    openapi_extra=KEY_READ,
)
async def list_crm_contacts(
    context: CurrentCompany,
    db: DbSession,
    party_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[PartyContactResponse]:
    """List contact persons linked to the company's customers and suppliers.

    Filter optionally by ``party_id`` or case-insensitive substring ``sok``.
    Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await crm_service.list_contacts(
        db,
        company=context.company,
        party_id=party_id,
        search=sok.replace("\x00", "") if sok is not None else None,
        limit=limit,
        offset=offset,
    )
    return [_contact_response(item) for item in items]


@router.post(
    "/companies/{company_id}/crm/kontakter",
    status_code=status.HTTP_201_CREATED,
    summary="Create a CRM contact person",
    openapi_extra=key_write("opprette en kontaktperson i CRM"),
)
async def create_crm_contact(
    payload: CreatePartyContactRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PartyContactResponse:
    """Create a contact person for a customer or supplier in this company.

    Setting ``is_primary=true`` automatically clears ``is_primary`` on other
    contacts for the same party. Returns 404 ``party_not_found`` if
    ``party_id`` does not belong to this company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    contact = await crm_service.create_contact(
        db,
        company=context.company,
        party_id=payload.party_id,
        full_name=payload.full_name,
        role_title=payload.role_title,
        email=payload.email,
        phone=payload.phone,
        is_primary=payload.is_primary,
        notes=payload.notes,
    )
    return _contact_response(contact)


@router.patch(
    "/companies/{company_id}/crm/kontakter/{contact_id}",
    summary="Update a CRM contact person",
    openapi_extra=key_write("oppdatere en kontaktperson i CRM"),
)
async def update_crm_contact(
    contact_id: int,
    payload: UpdatePartyContactRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PartyContactResponse:
    """Update fields on an existing contact person.

    Returns 404 ``crm_contact_not_found`` if the contact belongs to another
    company or does not exist. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    contact = await crm_service.update_contact(
        db,
        company=context.company,
        contact_id=contact_id,
        full_name=payload.full_name
        if "full_name" in fields and payload.full_name is not None
        else crm_service.UNSET,
        role_title=payload.role_title if "role_title" in fields else crm_service.UNSET,
        email=payload.email if "email" in fields else crm_service.UNSET,
        phone=payload.phone if "phone" in fields else crm_service.UNSET,
        is_primary=payload.is_primary
        if "is_primary" in fields and payload.is_primary is not None
        else crm_service.UNSET,
        notes=payload.notes if "notes" in fields else crm_service.UNSET,
    )
    return _contact_response(contact)


@router.delete(
    "/companies/{company_id}/crm/kontakter/{contact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a CRM contact person",
    openapi_extra=key_write("slette en kontaktperson i CRM"),
)
async def delete_crm_contact(
    contact_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a contact person from the company's CRM directory.

    Linked deals keep their commercial history with ``contact_id`` set to null.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await crm_service.delete_contact(db, company=context.company, contact_id=contact_id)


# --- Routes: Deals -------------------------------------------------------------------


@router.get(
    "/companies/{company_id}/crm/muligheter",
    summary="List CRM sales deals",
    openapi_extra=KEY_READ,
)
async def list_crm_deals(
    context: CurrentCompany,
    db: DbSession,
    stage: Annotated[DealStageLiteral | None, Query()] = None,
    party_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[CrmDealResponse]:
    """List sales pipeline deals for the company.

    Filter optionally by ``stage``, ``party_id``, or search string ``sok``.
    Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    Each deal includes its exact probability-weighted ``weighted_value_nok``.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await crm_service.list_deals(
        db,
        company=context.company,
        stage=stage,
        party_id=party_id,
        search=sok.replace("\x00", "") if sok is not None else None,
        limit=limit,
        offset=offset,
    )
    return [_deal_response(item) for item in items]


@router.post(
    "/companies/{company_id}/crm/muligheter",
    status_code=status.HTTP_201_CREATED,
    summary="Create a CRM sales deal",
    openapi_extra=key_write("opprette en salgsmulighet i CRM"),
)
async def create_crm_deal(
    payload: CreateCrmDealRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CrmDealResponse:
    """Create a sales pipeline opportunity (salgsmulighet).

    Optionally link to a registered customer/supplier (``party_id``), contact
    person (``contact_id``), and commercial quote (``quote_id``). Commercial
    record only: posts nothing to the general ledger. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    deal = await crm_service.create_deal(
        db,
        company=context.company,
        title=payload.title,
        stage=payload.stage,
        value_nok=payload.value_nok,
        probability_percent=payload.probability_percent,
        expected_close_date=payload.expected_close_date,
        party_id=payload.party_id,
        contact_id=payload.contact_id,
        quote_id=payload.quote_id,
        owner_user_id=user.id,
        lost_reason=payload.lost_reason,
        notes=payload.notes,
    )
    return _deal_response(deal)


@router.get(
    "/companies/{company_id}/crm/muligheter/{deal_id}",
    summary="Get one CRM sales deal",
    openapi_extra=KEY_READ,
)
async def get_crm_deal(
    deal_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> CrmDealResponse:
    """Fetch a single sales pipeline deal by id.

    Returns 404 ``crm_deal_not_found`` if missing or belonging to another
    company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    deal = await crm_service.get_deal(db, company=context.company, deal_id=deal_id)
    return _deal_response(deal)


@router.patch(
    "/companies/{company_id}/crm/muligheter/{deal_id}",
    summary="Update a CRM sales deal",
    openapi_extra=key_write("oppdatere en salgsmulighet i CRM"),
)
async def update_crm_deal(
    deal_id: int,
    payload: UpdateCrmDealRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CrmDealResponse:
    """Update stage, value, probability, expected close date, links, or notes on a deal.

    Moving ``stage`` to ``vunnet`` or ``tapt`` automatically sets
    ``probability_percent`` to ``100`` or ``0`` unless overridden in the same
    request. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    deal = await crm_service.update_deal(
        db,
        company=context.company,
        deal_id=deal_id,
        title=payload.title
        if "title" in fields and payload.title is not None
        else crm_service.UNSET,
        stage=payload.stage
        if "stage" in fields and payload.stage is not None
        else crm_service.UNSET,
        value_nok=payload.value_nok
        if "value_nok" in fields and payload.value_nok is not None
        else crm_service.UNSET,
        probability_percent=payload.probability_percent
        if "probability_percent" in fields and payload.probability_percent is not None
        else crm_service.UNSET,
        expected_close_date=payload.expected_close_date
        if "expected_close_date" in fields
        else crm_service.UNSET,
        party_id=payload.party_id if "party_id" in fields else crm_service.UNSET,
        contact_id=payload.contact_id if "contact_id" in fields else crm_service.UNSET,
        quote_id=payload.quote_id if "quote_id" in fields else crm_service.UNSET,
        lost_reason=payload.lost_reason if "lost_reason" in fields else crm_service.UNSET,
        notes=payload.notes if "notes" in fields else crm_service.UNSET,
    )
    return _deal_response(deal)


@router.delete(
    "/companies/{company_id}/crm/muligheter/{deal_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a CRM sales deal",
    openapi_extra=key_write("slette en salgsmulighet i CRM"),
)
async def delete_crm_deal(
    deal_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a sales pipeline deal.

    Linked activities remain in the timeline with ``deal_id`` cleared.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await crm_service.delete_deal(db, company=context.company, deal_id=deal_id)


# --- Routes: Activities & Follow-ups -------------------------------------------------


@router.get(
    "/companies/{company_id}/crm/aktiviteter",
    summary="List CRM activities and upcoming follow-up tasks",
    openapi_extra=KEY_READ,
)
async def list_crm_activities(
    context: CurrentCompany,
    db: DbSession,
    party_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
    deal_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
    activity_kind: Annotated[ActivityKindLiteral | None, Query()] = None,
    completed: Annotated[bool | None, Query()] = None,
    upcoming_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[CrmActivityResponse]:
    """List logged calls, meetings, emails, notes, and follow-up tasks.

    Pass ``upcoming_only=true`` to return only open activities with a
    ``due_date``, ordered earliest due date first. Paginate with ``limit``
    (1 to 500, default 100) and ``offset``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await crm_service.list_activities(
        db,
        company=context.company,
        party_id=party_id,
        deal_id=deal_id,
        activity_kind=activity_kind,
        completed=completed,
        upcoming_only=upcoming_only,
        limit=limit,
        offset=offset,
    )
    return [_activity_response(item) for item in items]


@router.post(
    "/companies/{company_id}/crm/aktiviteter",
    status_code=status.HTTP_201_CREATED,
    summary="Create a CRM activity or follow-up task",
    openapi_extra=key_write("registrere en CRM-aktivitet eller oppgave"),
)
async def create_crm_activity(
    payload: CreateCrmActivityRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CrmActivityResponse:
    """Log a call, meeting, email, note, or schedule a follow-up task.

    Links optionally to a customer/supplier (``party_id``) and/or sales deal
    (``deal_id``). Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    act = await crm_service.create_activity(
        db,
        company=context.company,
        activity_kind=payload.activity_kind,
        subject=payload.subject,
        body=payload.body,
        party_id=payload.party_id,
        deal_id=payload.deal_id,
        due_date=payload.due_date,
        completed=payload.completed,
        created_by_user_id=user.id,
    )
    return _activity_response(act)


@router.patch(
    "/companies/{company_id}/crm/aktiviteter/{activity_id}",
    summary="Update or complete a CRM activity",
    openapi_extra=key_write("oppdatere en CRM-aktivitet eller oppgave"),
)
async def update_crm_activity(
    activity_id: int,
    payload: UpdateCrmActivityRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CrmActivityResponse:
    """Update fields on an activity or mark a follow-up task completed/reopened.

    Automatically stamps or clears ``completed_at`` when ``completed`` changes.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    act = await crm_service.update_activity(
        db,
        company=context.company,
        activity_id=activity_id,
        activity_kind=payload.activity_kind
        if "activity_kind" in fields and payload.activity_kind is not None
        else crm_service.UNSET,
        subject=payload.subject
        if "subject" in fields and payload.subject is not None
        else crm_service.UNSET,
        body=payload.body if "body" in fields else crm_service.UNSET,
        due_date=payload.due_date if "due_date" in fields else crm_service.UNSET,
        completed=payload.completed
        if "completed" in fields and payload.completed is not None
        else crm_service.UNSET,
    )
    return _activity_response(act)


@router.delete(
    "/companies/{company_id}/crm/aktiviteter/{activity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a CRM activity",
    openapi_extra=key_write("slette en CRM-aktivitet"),
)
async def delete_crm_activity(
    activity_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a CRM activity or task from the company's timeline.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await crm_service.delete_activity(db, company=context.company, activity_id=activity_id)
