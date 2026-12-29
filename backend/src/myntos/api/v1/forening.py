"""Associations & nonprofits (lag og forening) API.

Covers member register CRUD, one-click batch annual dues (kontingent) draft
invoice generation with exempt VAT code ``"6"`` (when VAT-registered per
mval. § 3-13) or ``"0"``, donor gift register + annual
Gaveinnberetning (500 kr min / 25 000 kr max per donor, skatteloven § 6-50)
with CSV/XML exports, and simplified-model momskompensasjon calculator.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field, model_validator

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.files import file_response
from myntos.core.clock import as_utc
from myntos.core.formatting import filename_orgnr
from myntos.domain.forening import export as forening_export
from myntos.domain.forening import service
from myntos.domain.forening.models import AssociationMember, DonorGift
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.statutory import today_in_norway

router = APIRouter(prefix="/companies/{company_id}/forening", tags=["forening"])

CSV_CONTENT_TYPE = "text/csv; charset=utf-8"
XML_CONTENT_TYPE = "application/xml; charset=utf-8"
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


# --- Schemas ----------------------------------------------------------------------------


class MemberResponse(BaseModel):
    id: int
    company_id: int
    member_number: str
    full_name: str
    email: str | None
    party_id: int | None
    tier_name: str
    annual_dues_nok: Decimal
    joined_on: date
    active: bool
    created_at: datetime


class CreateMemberRequest(_SafeRequestModel):
    full_name: str = Field(min_length=1, max_length=200)
    member_number: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    party_id: int | None = None
    tier_name: str = Field(default="Ordinær", max_length=80)
    annual_dues_nok: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    joined_on: date | None = None
    active: bool = True


class UpdateMemberRequest(_SafeRequestModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=255)
    tier_name: str | None = Field(default=None, max_length=80)
    annual_dues_nok: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    active: bool | None = None


class BatchDuesRequest(_SafeRequestModel):
    year: int = Field(ge=2000, le=2100)
    due_date: date | None = None
    member_ids: list[int] | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=500)


class BatchDuesItemResponse(BaseModel):
    member_id: int
    member_number: str
    full_name: str
    party_id: int
    document_id: int
    amount_nok: Decimal


class BatchDuesResponse(BaseModel):
    company_id: int
    year: int
    created_count: int
    skipped_count: int
    total_amount_nok: Decimal
    items: list[BatchDuesItemResponse]


class DonorGiftResponse(BaseModel):
    id: int
    company_id: int
    donor_name: str
    donor_id_masked: str | None
    gift_date: date
    amount_nok: Decimal
    tax_deductible: bool
    transaction_pk: int | None
    notes: str | None
    created_at: datetime


class CreateDonorGiftRequest(_SafeRequestModel):
    donor_name: str = Field(min_length=1, max_length=200)
    donor_id_masked: str | None = Field(default=None, max_length=32)
    gift_date: date
    amount_nok: Decimal = Field(gt=Decimal("0.00"))
    tax_deductible: bool = True
    transaction_pk: int | None = None
    notes: str | None = Field(default=None, max_length=500)


class DonorSummaryResponse(BaseModel):
    donor_name: str
    donor_id_masked: str | None
    gift_count: int
    total_given_nok: Decimal
    qualifies: bool
    reportable_amount_nok: Decimal
    deductible_capped_nok: Decimal
    missing_identifier_warning: bool


class GaveinnberetningResponse(BaseModel):
    company_id: int
    financial_year: int
    min_threshold_nok: Decimal
    max_deduction_nok: Decimal
    total_gift_count: int
    total_gifts_nok: Decimal
    qualifying_donor_count: int
    total_reportable_nok: Decimal
    total_deductible_capped_nok: Decimal
    donors: list[DonorSummaryResponse]


class MomskompensasjonResponse(BaseModel):
    company_id: int
    financial_year: int
    ledger_operating_costs_nok: Decimal
    depreciation_excluded_nok: Decimal
    used_operating_costs_nok: Decimal
    deductions_nok: Decimal
    eligible_basis_nok: Decimal
    minimum_threshold_nok: Decimal
    meets_minimum_threshold: bool
    tier1_limit_nok: Decimal
    tier1_basis_nok: Decimal
    tier1_rate_percent: Decimal
    tier1_compensation_nok: Decimal
    tier2_basis_nok: Decimal
    tier2_rate_percent: Decimal
    tier2_compensation_nok: Decimal
    total_compensation_nok: Decimal


# --- Serializers ------------------------------------------------------------------------


def _member_resp(m: AssociationMember) -> MemberResponse:
    return MemberResponse(
        id=m.id,
        company_id=m.company_id,
        member_number=m.member_number,
        full_name=m.full_name,
        email=m.email,
        party_id=m.party_id,
        tier_name=m.tier_name,
        annual_dues_nok=m.annual_dues_nok,
        joined_on=m.joined_on,
        active=m.active,
        created_at=as_utc(m.created_at),
    )


def _gift_resp(g: DonorGift) -> DonorGiftResponse:
    return DonorGiftResponse(
        id=g.id,
        company_id=g.company_id,
        donor_name=g.donor_name,
        donor_id_masked=g.donor_id_masked,
        gift_date=g.gift_date,
        amount_nok=g.amount_nok,
        tax_deductible=g.tax_deductible,
        transaction_pk=g.transaction_pk,
        notes=g.notes,
        created_at=as_utc(g.created_at),
    )


# --- Routes: Members & Batch Kontingent -------------------------------------------------


@router.get(
    "/medlemmer",
    response_model=list[MemberResponse],
    summary="List association members",
    openapi_extra=KEY_READ,
)
async def list_association_members(
    context: CurrentCompany,
    db: DbSession,
    kun_aktive: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[MemberResponse]:
    """List members registered in this association, optionally filtering to active members.

    Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_members(
        db,
        company=context.company,
        active_only=kun_aktive,
        limit=limit,
        offset=offset,
    )
    return [_member_resp(m) for m in rows]


@router.post(
    "/medlemmer",
    response_model=MemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new association member",
    openapi_extra=key_write("registrere et foreningsmedlem"),
)
async def create_association_member(
    payload: CreateMemberRequest,
    context: CurrentCompany,
    db: DbSession,
) -> MemberResponse:
    """Register a member with membership tier and annual dues (kontingent).

    Auto-generates ``member_number`` (``M-0001``, …) when omitted.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_member(
        db,
        company=context.company,
        full_name=payload.full_name,
        member_number=payload.member_number,
        email=payload.email,
        party_id=payload.party_id,
        tier_name=payload.tier_name,
        annual_dues_nok=payload.annual_dues_nok,
        joined_on=payload.joined_on,
        active=payload.active,
    )
    await db.commit()
    return _member_resp(row)


@router.patch(
    "/medlemmer/{member_id}",
    response_model=MemberResponse,
    summary="Update an association member",
    openapi_extra=key_write("oppdatere et foreningsmedlem"),
)
async def update_association_member(
    member_id: int,
    payload: UpdateMemberRequest,
    context: CurrentCompany,
    db: DbSession,
) -> MemberResponse:
    """Update an association member's name, email, membership tier, annual dues (`kontingent`), or
    active flag.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_member(
        db,
        company=context.company,
        member_id=member_id,
        full_name=payload.full_name,
        email=payload.email,
        tier_name=payload.tier_name,
        annual_dues_nok=payload.annual_dues_nok,
        active=payload.active,
    )
    await db.commit()
    return _member_resp(row)


@router.delete(
    "/medlemmer/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an association member",
    openapi_extra=key_write("slette et foreningsmedlem"),
)
async def delete_association_member(
    member_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a member record from the association register (`medlemsregister`) without
    altering issued invoices.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_member(db, company=context.company, member_id=member_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/kontingent/fakturer",
    response_model=BatchDuesResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Batch-generate exempt annual dues (kontingent) draft invoices",
    openapi_extra=key_write("opprette kontingentfakturaer som utkast"),
)
async def generate_kontingent_invoices(
    payload: BatchDuesRequest,
    context: CurrentCompany,
    db: DbSession,
) -> BatchDuesResponse:
    """Create draft sales invoices (VAT code ``6`` when VAT-registered per mval. § 3-13, else ``0``)
    for active members' annual dues.

    Automatically creates a customer ``Party`` for any member not yet linked to
    one, then creates an unissued draft invoice ready for review and issue on
    ``/faktura/``. Membership dues for nonprofits are outside the VAT act.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    res = await service.generate_dues_draft_invoices(
        db,
        company=context.company,
        year=payload.year,
        due_date=payload.due_date,
        member_ids=payload.member_ids,
        note=payload.note,
    )
    await db.commit()
    return BatchDuesResponse(
        company_id=context.company.id,
        year=res.year,
        created_count=res.created_count,
        skipped_count=res.skipped_count,
        total_amount_nok=res.total_amount_nok,
        items=[
            BatchDuesItemResponse(
                member_id=it.member_id,
                member_number=it.member_number,
                full_name=it.full_name,
                party_id=it.party_id,
                document_id=it.document_id,
                amount_nok=it.amount_nok,
            )
            for it in res.items
        ],
    )


# --- Routes: Donor Gifts & Gaveinnberetning ---------------------------------------------


@router.get(
    "/gaver",
    response_model=list[DonorGiftResponse],
    summary="List registered donor gifts",
    openapi_extra=KEY_READ,
)
async def list_donor_gifts(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[DonorGiftResponse]:
    """List monetary gifts received from donors (`gaver`), optionally filtered by calendar year
    for § 6-50 reporting. Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_gifts(
        db,
        company=context.company,
        financial_year=aar,
        limit=limit,
        offset=offset,
    )
    return [_gift_resp(g) for g in rows]


@router.post(
    "/gaver",
    response_model=DonorGiftResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a donor gift for Gaveinnberetning",
    openapi_extra=key_write("registrere en gave fra giver"),
)
async def create_donor_gift(
    payload: CreateDonorGiftRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> DonorGiftResponse:
    """Record a monetary donation.

    Any 11-digit national ID supplied in ``donor_id_masked`` is automatically
    masked to ``DDMMYY*****`` so plaintext fnr is never persisted unencrypted.
    9-digit organisation numbers are stored verbatim.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_gift(
        db,
        company=context.company,
        user_id=user.id,
        donor_name=payload.donor_name,
        donor_id_masked=payload.donor_id_masked,
        gift_date=payload.gift_date,
        amount_nok=payload.amount_nok,
        tax_deductible=payload.tax_deductible,
        transaction_pk=payload.transaction_pk,
        notes=payload.notes,
    )
    await db.commit()
    return _gift_resp(row)


@router.delete(
    "/gaver/{gift_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a registered donor gift",
    openapi_extra=key_write("slette en registrert gave"),
)
async def delete_donor_gift(
    gift_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Remove a donor gift entry from the association gift register (`gaver`); never alters
    posted GL vouchers.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_gift(db, company=context.company, gift_id=gift_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/gaveinnberetning",
    response_model=GaveinnberetningResponse,
    summary="Compute annual Gaveinnberetning summary (skatteloven § 6-50)",
    openapi_extra=KEY_READ,
)
async def get_gaveinnberetning(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> GaveinnberetningResponse:
    """Summarize tax-deductible gifts per donor for ``aar`` (500 kr min / 25 000 kr max)."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.compute_gaveinnberetning(db, company=context.company, financial_year=year)
    return GaveinnberetningResponse(
        company_id=rep.company_id,
        financial_year=rep.financial_year,
        min_threshold_nok=rep.min_threshold_nok,
        max_deduction_nok=rep.max_deduction_nok,
        total_gift_count=rep.total_gift_count,
        total_gifts_nok=rep.total_gifts_nok,
        qualifying_donor_count=rep.qualifying_donor_count,
        total_reportable_nok=rep.total_reportable_nok,
        total_deductible_capped_nok=rep.total_deductible_capped_nok,
        donors=[
            DonorSummaryResponse(
                donor_name=d.donor_name,
                donor_id_masked=d.donor_id_masked,
                gift_count=d.gift_count,
                total_given_nok=d.total_given_nok,
                qualifies=d.qualifies,
                reportable_amount_nok=d.reportable_amount_nok,
                deductible_capped_nok=d.deductible_capped_nok,
                missing_identifier_warning=d.missing_identifier_warning,
            )
            for d in rep.donors
        ],
    )


@router.get(
    "/gaveinnberetning/csv",
    summary="Download annual Gaveinnberetning as Norwegian Excel CSV",
    openapi_extra=KEY_READ,
)
async def download_gaveinnberetning_csv(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Export annual Gaveinnberetning donor summary (skatteloven § 6-50) as UTF-8 BOM semicolon
    Excel CSV.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.compute_gaveinnberetning(db, company=context.company, financial_year=year)
    csv_bytes = forening_export.render_gaveinnberetning_csv(context.company, rep)
    slug = filename_orgnr(context.company.orgnr, company_id=context.company.id)
    return file_response(
        csv_bytes,
        media_type=CSV_CONTENT_TYPE,
        filename=f"gaveinnberetning_{slug}_{year}.csv",
    )


@router.get(
    "/gaveinnberetning/xml",
    summary="Download annual Gaveinnberetning XML for Skatteetaten",
    openapi_extra=KEY_READ,
)
async def download_gaveinnberetning_xml(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Export qualifying donors (>= 500 kr under skatteloven § 6-50) as Gaveinnberetning XML for
    Skatteetaten.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    orgnr = require_company_orgnr(context.company, feature="Gaveinnberetning (skatteloven § 6-50)")
    year = aar or today_in_norway().year
    rep = await service.compute_gaveinnberetning(db, company=context.company, financial_year=year)
    xml_bytes = forening_export.render_gaveinnberetning_xml(context.company, rep)
    return file_response(
        xml_bytes,
        media_type=XML_CONTENT_TYPE,
        filename=f"gaveinnberetning_{orgnr}_{year}.xml",
    )


# --- Routes: Momskompensasjon (Forenklet modell) ----------------------------------------


@router.get(
    "/momskompensasjon",
    response_model=MomskompensasjonResponse,
    summary="Calculate simplified-model momskompensasjon for nonprofits",
    openapi_extra=KEY_READ,
)
async def get_momskompensasjon(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    fradrag_nok: Annotated[Decimal, Query(ge=Decimal("0.00"))] = Decimal("0.00"),
    driftskostnader_nok: Annotated[Decimal | None, Query(ge=Decimal("0.00"))] = None,
) -> MomskompensasjonResponse:
    """Calculate Norwegian simplified-model momskompensasjon (forskrift § 8).

    Reads booked operating costs (accounts 4000-7999 excluding 6000-6099
    depreciation) for ``aar`` unless ``driftskostnader_nok`` overrides the base.
    Applies the 100 000 kr minimum threshold, 8 % up to 7 000 000 kr, and 6 %
    above 7 000 000 kr.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    res = await service.calculate_momskompensasjon(
        db,
        company=context.company,
        financial_year=year,
        deductions_nok=fradrag_nok,
        override_operating_costs_nok=driftskostnader_nok,
    )
    return MomskompensasjonResponse(
        company_id=res.company_id,
        financial_year=res.financial_year,
        ledger_operating_costs_nok=res.ledger_operating_costs_nok,
        depreciation_excluded_nok=res.depreciation_excluded_nok,
        used_operating_costs_nok=res.used_operating_costs_nok,
        deductions_nok=res.deductions_nok,
        eligible_basis_nok=res.eligible_basis_nok,
        minimum_threshold_nok=res.minimum_threshold_nok,
        meets_minimum_threshold=res.meets_minimum_threshold,
        tier1_limit_nok=res.tier1_limit_nok,
        tier1_basis_nok=res.tier1_basis_nok,
        tier1_rate_percent=res.tier1_rate_percent,
        tier1_compensation_nok=res.tier1_compensation_nok,
        tier2_basis_nok=res.tier2_basis_nok,
        tier2_rate_percent=res.tier2_rate_percent,
        tier2_compensation_nok=res.tier2_compensation_nok,
        total_compensation_nok=res.total_compensation_nok,
    )
