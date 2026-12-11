"""Climate & ESG accounting (klimaregnskap) API.

Computes Scope 1, Scope 2, and Scope 3 CO2e emissions deterministically from
booked NS 4102 operating expenses combined with physical activity overrides
(kWh, diesel/petrol litres, km driven/flown, or direct kg CO2e), with YoY
comparison, CO2e intensity per MNOK revenue, and EFRAG VSME PDF & Excel CSV
exports.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.files import file_response
from myntos.core.formatting import filename_orgnr
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.klima import export as klima_export
from myntos.domain.klima import factors, service
from myntos.domain.klima.models import ClimateActivityOverride
from myntos.domain.ledger.statutory import today_in_norway

router = APIRouter(prefix="/companies/{company_id}/klima", tags=["klima"])

CSV_CONTENT_TYPE = "text/csv; charset=utf-8"


# --- Schemas ----------------------------------------------------------------------------


class SpendFactorResponse(BaseModel):
    account_from: int
    account_to: int
    scope: str
    category: str
    category_label: str
    kg_co2e_per_1000_nok: Decimal
    source_note: str


class ActivityFactorResponse(BaseModel):
    unit: str
    label: str
    default_scope: str
    default_category: str
    kg_co2e_per_unit: Decimal
    source_note: str


class FactorsCatalogueResponse(BaseModel):
    company_id: int
    spend_factors: list[SpendFactorResponse]
    activity_factors: list[ActivityFactorResponse]


class ClimateOverrideResponse(BaseModel):
    id: int
    company_id: int
    financial_year: int
    scope: str
    category: str
    description: str
    activity_amount: Decimal
    activity_unit: str
    co2e_kg: Decimal
    created_at: datetime


class CreateClimateOverrideRequest(BaseModel):
    financial_year: int = Field(ge=2000, le=2100)
    scope: str = Field(max_length=16)
    category: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=255)
    activity_amount: Decimal = Field(ge=Decimal("0"))
    activity_unit: str = Field(max_length=24)
    co2e_kg: Decimal | None = Field(default=None, ge=Decimal("0"))


class SpendEmissionLineResponse(BaseModel):
    account_number: str
    account_description: str
    scope: str
    category: str
    category_label: str
    spend_nok: Decimal
    factor_kg_per_1000_nok: Decimal
    co2e_kg: Decimal


class CategoryEmissionResponse(BaseModel):
    scope: str
    category: str
    label: str
    source: str
    co2e_kg: Decimal
    share_percent: Decimal


class ClimateReportResponse(BaseModel):
    company_id: int
    financial_year: int
    scope_1_kg: Decimal
    scope_2_kg: Decimal
    scope_3_kg: Decimal
    spend_based_kg: Decimal
    activity_based_kg: Decimal
    total_co2e_kg: Decimal
    total_co2e_tonnes: Decimal
    prior_year: int
    prior_year_total_kg: Decimal
    yoy_change_kg: Decimal
    yoy_change_percent: Decimal | None
    revenue_nok: Decimal
    intensity_kg_per_mnok: Decimal | None
    spend_lines: list[SpendEmissionLineResponse]
    overrides: list[ClimateOverrideResponse]
    categories: list[CategoryEmissionResponse]


# --- Serializers ------------------------------------------------------------------------


def _override_resp(ov: ClimateActivityOverride) -> ClimateOverrideResponse:
    return ClimateOverrideResponse(
        id=ov.id,
        company_id=ov.company_id,
        financial_year=ov.financial_year,
        scope=ov.scope,
        category=ov.category,
        description=ov.description,
        activity_amount=ov.activity_amount,
        activity_unit=ov.activity_unit,
        co2e_kg=ov.co2e_kg,
        created_at=ov.created_at,
    )


# --- Routes -----------------------------------------------------------------------------


@router.get(
    "/faktorer",
    response_model=FactorsCatalogueResponse,
    summary="List Norwegian spend-based and activity-based CO2e emission factors",
    openapi_extra=KEY_READ,
)
async def list_climate_factors(context: CurrentCompany) -> FactorsCatalogueResponse:
    """Return the deterministic Norwegian GHG emission factors mapped to NS 4102 accounts."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    return FactorsCatalogueResponse(
        company_id=context.company.id,
        spend_factors=[
            SpendFactorResponse(
                account_from=r.account_from,
                account_to=r.account_to,
                scope=r.scope.value,
                category=r.category,
                category_label=r.category_label,
                kg_co2e_per_1000_nok=r.kg_co2e_per_1000_nok,
                source_note=r.source_note,
            )
            for r in factors.SPEND_FACTOR_RULES
        ],
        activity_factors=[
            ActivityFactorResponse(
                unit=a.unit.value,
                label=a.label,
                default_scope=a.default_scope.value,
                default_category=a.default_category,
                kg_co2e_per_unit=a.kg_co2e_per_unit,
                source_note=a.source_note,
            )
            for a in factors.ACTIVITY_FACTORS
        ],
    )


@router.get(
    "/rapport",
    response_model=ClimateReportResponse,
    summary="Compute Scope 1/2/3 climate and ESG report for a financial year",
    openapi_extra=KEY_READ,
)
async def get_climate_report(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> ClimateReportResponse:
    """Compute Scope 1, Scope 2, and Scope 3 CO2e emissions for ``aar`` with YoY & intensity.

    Combines deterministic spend-based factors over posted NS 4102 expense
    accounts with stored physical activity overrides (kWh, fuel litres, km).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.build_climate_report(db, company=context.company, financial_year=year)
    return ClimateReportResponse(
        company_id=rep.company_id,
        financial_year=rep.financial_year,
        scope_1_kg=rep.scope_1_kg,
        scope_2_kg=rep.scope_2_kg,
        scope_3_kg=rep.scope_3_kg,
        spend_based_kg=rep.spend_based_kg,
        activity_based_kg=rep.activity_based_kg,
        total_co2e_kg=rep.total_co2e_kg,
        total_co2e_tonnes=rep.total_co2e_tonnes,
        prior_year=rep.prior_year,
        prior_year_total_kg=rep.prior_year_total_kg,
        yoy_change_kg=rep.yoy_change_kg,
        yoy_change_percent=rep.yoy_change_percent,
        revenue_nok=rep.revenue_nok,
        intensity_kg_per_mnok=rep.intensity_kg_per_mnok,
        spend_lines=[
            SpendEmissionLineResponse(
                account_number=ln.account_number,
                account_description=ln.account_description,
                scope=ln.scope,
                category=ln.category,
                category_label=ln.category_label,
                spend_nok=ln.spend_nok,
                factor_kg_per_1000_nok=ln.factor_kg_per_1000_nok,
                co2e_kg=ln.co2e_kg,
            )
            for ln in rep.spend_lines
        ],
        overrides=[_override_resp(ov) for ov in rep.overrides],
        categories=[
            CategoryEmissionResponse(
                scope=c.scope,
                category=c.category,
                label=c.label,
                source=c.source,
                co2e_kg=c.co2e_kg,
                share_percent=c.share_percent,
            )
            for c in rep.categories
        ],
    )


@router.get(
    "/aktiviteter",
    response_model=list[ClimateOverrideResponse],
    summary="List activity-based climate emission entries",
    openapi_extra=KEY_READ,
)
async def list_climate_overrides(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> list[ClimateOverrideResponse]:
    """List physical activity climate emission overrides (kWh, diesel/petrol litres, km
    driven/flown, or direct kg CO2e).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_overrides(db, company=context.company, financial_year=aar)
    return [_override_resp(ov) for ov in rows]


@router.post(
    "/aktiviteter",
    response_model=ClimateOverrideResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an activity-based climate emission entry",
    openapi_extra=key_write("registrere en klimadata-aktivitet"),
)
async def create_climate_override(
    payload: CreateClimateOverrideRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ClimateOverrideResponse:
    """Record a physical activity entry (kWh, liter_diesel, liter_bensin, km_bil, km_fly, kg_co2e).

    Automatically computes ``co2e_kg`` using Norwegian standard factors when
    ``co2e_kg`` is omitted.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_override(
        db,
        company=context.company,
        user_id=user.id,
        financial_year=payload.financial_year,
        scope=payload.scope,
        category=payload.category,
        description=payload.description,
        activity_amount=payload.activity_amount,
        activity_unit=payload.activity_unit,
        co2e_kg=payload.co2e_kg,
    )
    await db.commit()
    return _override_resp(row)


@router.delete(
    "/aktiviteter/{override_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an activity-based climate emission entry",
    openapi_extra=key_write("slette en klimadata-aktivitet"),
)
async def delete_climate_override(
    override_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a stored physical activity climate emission entry (`klimadata-aktivitet`) within
    ``company_id``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_override(db, company=context.company, override_id=override_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/pdf",
    summary="Download EFRAG VSME Sustainability Summary as A4 PDF",
    openapi_extra=KEY_READ,
)
async def download_climate_vsme_pdf(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Download the EFRAG VSME Basic Module Sustainability Summary (B1 & B3) as A4 PDF."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.build_climate_report(db, company=context.company, financial_year=year)
    pdf_bytes = klima_export.render_vsme_pdf(context.company, rep)
    slug = filename_orgnr(context.company.orgnr, company_id=context.company.id)
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=f"klimaregnskap_vsme_{slug}_{year}.pdf",
    )


@router.get(
    "/csv",
    summary="Download Climate & ESG report as Norwegian Excel CSV",
    openapi_extra=KEY_READ,
)
async def download_climate_csv(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Download Scope 1/2/3 climate data (spend-based + activity entries) as Excel CSV."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.build_climate_report(db, company=context.company, financial_year=year)
    csv_bytes = klima_export.render_klima_csv(context.company, rep)
    return file_response(
        csv_bytes,
        media_type=CSV_CONTENT_TYPE,
        filename=(
            f"klimaregnskap_{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
            f"_{year}.csv"
        ),
    )
