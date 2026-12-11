"""Group consolidation (konsern) and advanced Norwegian tax API.

Covers:
- Corporate groups (konsern), member companies (mor/datter), intercompany
  eliminations, and consolidated Resultatregnskap & Balanse (JSON, PDF, CSV).
- Mellombalanse per any chosen cutoff date (aksjeloven § 8-2a, JSON & A4 PDF).
- RF-1321 summary & Altinn XML for payments to self-employed contractors
  (skatteforvaltningsloven § 7-10).
- Advanced corporate & partnership tax schedules: SkatteFUNN (§ 16-40),
  Konsernbidrag (§§ 10-2 to 10-4), Rentebegrensning (§ 6-41), and DA/ANS
  deltakerfastsetting (RF-1215 / § 10-42).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.formatting import filename_orgnr
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.konsern import avanser_skatt, service
from myntos.domain.konsern import export as konsern_export
from myntos.domain.konsern.models import IntercompanyElimination
from myntos.domain.ledger.statutory import today_in_norway

router = APIRouter(prefix="/companies/{company_id}/konsern", tags=["konsern"])

CSV_CONTENT_TYPE = "text/csv; charset=utf-8"
XML_CONTENT_TYPE = "application/xml; charset=utf-8"

ScheduleKindPath = Annotated[
    str,
    Path(
        description=(
            "Schedule kind: 'skattefunn', 'konsernbidrag', 'rentebegrensning', "
            "or 'deltakerfastsetting'."
        )
    ),
]


# --- Schemas ----------------------------------------------------------------------------


class GroupMemberResponse(BaseModel):
    id: int
    group_id: int
    member_company_id: int
    member_company_name: str
    member_orgnr: str | None
    ownership_percent: Decimal
    role: str


class GroupResponse(BaseModel):
    id: int
    company_id: int
    name: str
    description: str | None
    created_at: datetime
    members: list[GroupMemberResponse]


class CreateGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)


class AddGroupMemberRequest(BaseModel):
    member_company_id: int
    ownership_percent: Decimal = Field(
        default=Decimal("100.00"), gt=Decimal("0"), le=Decimal("100")
    )
    role: str = Field(default="datter", max_length=16)


class EliminationResponse(BaseModel):
    id: int
    company_id: int
    group_id: int
    financial_year: int
    account_number: str
    description: str
    debit: Decimal
    credit: Decimal
    created_at: datetime


class CreateEliminationRequest(BaseModel):
    financial_year: int = Field(ge=2000, le=2100)
    account_number: str = Field(min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=255)
    debit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    credit: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))


class AccountFigureResponse(BaseModel):
    account_number: str
    description: str
    amount: Decimal


class ConsolidatedLineResponse(BaseModel):
    key: str
    label: str
    kind: str
    sum_companies: Decimal
    eliminations: Decimal
    consolidated: Decimal
    accounts: list[AccountFigureResponse]


class ConsolidatedMemberSummaryResponse(BaseModel):
    company_id: int
    company_name: str
    orgnr: str | None
    role: str
    ownership_percent: Decimal
    driftsinntekter: Decimal
    driftsresultat: Decimal
    arsresultat: Decimal
    sum_eiendeler: Decimal
    sum_egenkapital: Decimal
    sum_gjeld: Decimal
    minority_share_result: Decimal
    minority_share_equity: Decimal


class ConsolidatedReportResponse(BaseModel):
    company_id: int
    group_id: int
    group_name: str
    financial_year: int
    members: list[ConsolidatedMemberSummaryResponse]
    eliminations: list[EliminationResponse]
    elimination_debit_total: Decimal
    elimination_credit_total: Decimal
    eliminations_balanced: bool
    result_lines: list[ConsolidatedLineResponse]
    balance_lines: list[ConsolidatedLineResponse]
    consolidated_result: Decimal
    majority_share_result: Decimal
    minority_share_result: Decimal
    consolidated_equity: Decimal
    majority_share_equity: Decimal
    minority_share_equity: Decimal


class SimpleLineResponse(BaseModel):
    key: str
    label: str
    kind: str
    amount: Decimal
    accounts: list[AccountFigureResponse]


class MellombalanseResponse(BaseModel):
    company_id: int
    company_name: str
    orgnr: str | None
    start_date: date
    as_of_date: date
    voucher_count: int
    last_entry: date | None
    sum_eiendeler: Decimal
    sum_egenkapital: Decimal
    bundet_egenkapital: Decimal
    fri_egenkapital_estimat: Decimal
    sum_gjeld: Decimal
    resultat_ytd: Decimal
    result_lines: list[SimpleLineResponse]
    balance_lines: list[SimpleLineResponse]


class Rf1321RowResponse(BaseModel):
    party_id: int
    party_number: str
    name: str
    orgnr: str | None
    address: str | None
    total_excl_vat: Decimal
    voucher_count: int


class Rf1321Response(BaseModel):
    company_id: int
    financial_year: int
    contractor_count: int
    total_excl_vat: Decimal
    rows: list[Rf1321RowResponse]


class SaveScheduleRequest(BaseModel):
    financial_year: int = Field(ge=2000, le=2100)
    payload: dict[str, Any] = Field(default_factory=dict)


class PreviewScheduleRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


class ScheduleResponse(BaseModel):
    company_id: int
    financial_year: int
    schedule_kind: str
    saved: bool
    updated_at: datetime | None
    data: dict[str, Any] | None


# --- Serializers ------------------------------------------------------------------------


def _group_resp(v: service.GroupView) -> GroupResponse:
    return GroupResponse(
        id=v.id,
        company_id=v.company_id,
        name=v.name,
        description=v.description,
        created_at=v.created_at,
        members=[
            GroupMemberResponse(
                id=m.id,
                group_id=m.group_id,
                member_company_id=m.member_company_id,
                member_company_name=m.member_company_name,
                member_orgnr=m.member_orgnr,
                ownership_percent=m.ownership_percent,
                role=m.role,
            )
            for m in v.members
        ],
    )


def _elim_resp(e: IntercompanyElimination) -> EliminationResponse:
    return EliminationResponse(
        id=e.id,
        company_id=e.company_id,
        group_id=e.group_id,
        financial_year=e.financial_year,
        account_number=e.account_number,
        description=e.description,
        debit=e.debit,
        credit=e.credit,
        created_at=e.created_at,
    )


def _cons_line_resp(ln: service.ConsolidatedLine) -> ConsolidatedLineResponse:
    return ConsolidatedLineResponse(
        key=ln.key,
        label=ln.label,
        kind=ln.kind.value,
        sum_companies=ln.sum_companies,
        eliminations=ln.eliminations,
        consolidated=ln.consolidated,
        accounts=[
            AccountFigureResponse(
                account_number=a.account_number,
                description=a.description,
                amount=a.amount,
            )
            for a in ln.accounts
        ],
    )


# --- Routes: Groups & Members -----------------------------------------------------------


@router.get(
    "/grupper",
    response_model=list[GroupResponse],
    summary="List corporate groups configured for this company",
    openapi_extra=KEY_READ,
)
async def list_konsern_groups(
    context: CurrentCompany, user: CurrentUser, db: DbSession
) -> list[GroupResponse]:
    """List every corporate group (konsern) owned by the company.

    Returns each group with its configured parent (``mor``) and subsidiary
    (``datter``) companies and ownership percentages. Only displays names and
    orgnr for member companies the caller holds ``ledger:read`` on.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    groups = await service.list_groups(
        db,
        company=context.company,
        user_id=user.id,
        pinned_company_id=context.company.id if context.agent_key is not None else None,
    )
    return [_group_resp(g) for g in groups]


@router.post(
    "/grupper",
    response_model=GroupResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a corporate group (konsern)",
    openapi_extra=key_write("opprette et konsern"),
)
async def create_konsern_group(
    payload: CreateGroupRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> GroupResponse:
    """Create a new corporate group owned by this parent company.

    Automatically adds the owning company as ``mor`` with 100.00 % ownership.
    Subsidiaries can then be added with ``POST .../grupper/{group_id}/medlemmer``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    created = await service.create_group(
        db,
        company=context.company,
        user_id=user.id,
        name=payload.name,
        description=payload.description,
    )
    await db.commit()
    return _group_resp(created)


@router.delete(
    "/grupper/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a corporate group configuration",
    openapi_extra=key_write("slette et konsern"),
)
async def delete_konsern_group(
    group_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a group configuration and its intercompany elimination lines.

    Does not touch any company's general ledger vouchers.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_group(db, company=context.company, group_id=group_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/grupper/{group_id}/medlemmer",
    response_model=GroupMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a parent or subsidiary company to a group",
    openapi_extra=key_write("legge til et selskap i konsernet"),
)
async def add_konsern_group_member(
    group_id: int,
    payload: AddGroupMemberRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> GroupMemberResponse:
    """Add a company (``mor`` or ``datter``) with its ownership percentage to the group.

    Verifies the caller holds ``CompanyMembership`` with ``ledger:read`` on the
    target ``member_company_id`` before linking it, returning 404 when the
    company does not exist or the caller has no access.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    member = await service.add_group_member(
        db,
        company=context.company,
        user_id=user.id,
        agent_key=context.agent_key,
        group_id=group_id,
        member_company_id=payload.member_company_id,
        ownership_percent=payload.ownership_percent,
        role=payload.role,
    )
    await db.commit()
    return GroupMemberResponse(
        id=member.id,
        group_id=member.group_id,
        member_company_id=member.member_company_id,
        member_company_name=member.member_company_name,
        member_orgnr=member.member_orgnr,
        ownership_percent=member.ownership_percent,
        role=member.role,
    )


@router.delete(
    "/grupper/{group_id}/medlemmer/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member company from a corporate group",
    openapi_extra=key_write("fjerne et selskap fra konsernet"),
)
async def remove_konsern_group_member(
    group_id: int,
    member_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Remove a member company from the corporate group (`konsern`) configuration without
    altering any ledger.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.remove_group_member(
        db, company=context.company, group_id=group_id, member_id=member_id
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Routes: Intercompany Eliminations --------------------------------------------------


@router.get(
    "/grupper/{group_id}/elimineringer",
    response_model=list[EliminationResponse],
    summary="List intercompany elimination lines for a group",
    openapi_extra=KEY_READ,
)
async def list_konsern_eliminations(
    group_id: int,
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> list[EliminationResponse]:
    """List manual intercompany elimination lines (internal revenue, receivables, shares)."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_eliminations(
        db, company=context.company, group_id=group_id, financial_year=aar
    )
    return [_elim_resp(r) for r in rows]


@router.post(
    "/grupper/{group_id}/elimineringer",
    response_model=EliminationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an intercompany elimination line",
    openapi_extra=key_write("registrere en konserneliminering"),
)
async def create_konsern_elimination(
    group_id: int,
    payload: CreateEliminationRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> EliminationResponse:
    """Record one debit or credit intercompany elimination line for a financial year.

    Elimination lines adjust the consolidated Resultatregnskap and Balanse
    without posting vouchers into any company's general ledger. Enter matching
    debit and credit lines so total eliminations balance.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_elimination(
        db,
        company=context.company,
        user_id=user.id,
        group_id=group_id,
        financial_year=payload.financial_year,
        account_number=payload.account_number,
        description=payload.description,
        debit=payload.debit,
        credit=payload.credit,
    )
    await db.commit()
    return _elim_resp(row)


@router.delete(
    "/grupper/{group_id}/elimineringer/{elimination_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an intercompany elimination line",
    openapi_extra=key_write("slette en konserneliminering"),
)
async def delete_konsern_elimination(
    group_id: int,
    elimination_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Remove an intercompany elimination adjustment line (`konserneliminering`) from the corporate
    group.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_elimination(
        db, company=context.company, group_id=group_id, elimination_id=elimination_id
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Routes: Consolidated Statements (JSON / PDF / CSV) ---------------------------------


@router.get(
    "/grupper/{group_id}/konsolidering",
    response_model=ConsolidatedReportResponse,
    summary="Compute consolidated Resultatregnskap and Balanse",
    openapi_extra=KEY_READ,
)
async def get_konsern_consolidation(
    group_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> ConsolidatedReportResponse:
    """Consolidate Resultatregnskap and Balanse across all member companies for ``aar``.

    Verifies the caller holds ``CompanyMembership`` with ``ledger:read`` on every
    member company before reading any ledger balances. Subtracts intercompany
    eliminations and splits consolidated profit and equity between majority and
    non-controlling (minority) interests based on ``ownership_percent``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.consolidate_group(
        db,
        company=context.company,
        user_id=user.id,
        agent_key=context.agent_key,
        group_id=group_id,
        financial_year=year,
    )
    return ConsolidatedReportResponse(
        company_id=context.company.id,
        group_id=rep.group_id,
        group_name=rep.group_name,
        financial_year=rep.financial_year,
        members=[
            ConsolidatedMemberSummaryResponse(
                company_id=m.company_id,
                company_name=m.company_name,
                orgnr=m.orgnr,
                role=m.role,
                ownership_percent=m.ownership_percent,
                driftsinntekter=m.driftsinntekter,
                driftsresultat=m.driftsresultat,
                arsresultat=m.arsresultat,
                sum_eiendeler=m.sum_eiendeler,
                sum_egenkapital=m.sum_egenkapital,
                sum_gjeld=m.sum_gjeld,
                minority_share_result=m.minority_share_result,
                minority_share_equity=m.minority_share_equity,
            )
            for m in rep.members
        ],
        eliminations=[_elim_resp(e) for e in rep.eliminations],
        elimination_debit_total=rep.elimination_debit_total,
        elimination_credit_total=rep.elimination_credit_total,
        eliminations_balanced=rep.eliminations_balanced,
        result_lines=[_cons_line_resp(ln) for ln in rep.result_lines],
        balance_lines=[_cons_line_resp(ln) for ln in rep.balance_lines],
        consolidated_result=rep.consolidated_result,
        majority_share_result=rep.majority_share_result,
        minority_share_result=rep.minority_share_result,
        consolidated_equity=rep.consolidated_equity,
        majority_share_equity=rep.majority_share_equity,
        minority_share_equity=rep.minority_share_equity,
    )


@router.get(
    "/grupper/{group_id}/konsolidering/pdf",
    summary="Download consolidated group statements as A4 PDF",
    openapi_extra=KEY_READ,
)
async def download_konsern_consolidation_pdf(
    group_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Download the consolidated group Resultatregnskap & Balanse (`konsernregnskap`) as a
    landscape A4 PDF.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.consolidate_group(
        db,
        company=context.company,
        user_id=user.id,
        agent_key=context.agent_key,
        group_id=group_id,
        financial_year=year,
    )
    pdf_bytes = konsern_export.render_consolidated_pdf(context.company, rep)
    slug = filename_orgnr(context.company.orgnr, company_id=context.company.id)
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=f"konsernregnskap_{slug}_{year}.pdf",
    )


@router.get(
    "/grupper/{group_id}/konsolidering/csv",
    summary="Download consolidated group statements as Norwegian Excel CSV",
    openapi_extra=KEY_READ,
)
async def download_konsern_consolidation_csv(
    group_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Download consolidated group Resultatregnskap & Balanse as UTF-8 BOM semicolon-delimited Excel
    CSV.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.consolidate_group(
        db,
        company=context.company,
        user_id=user.id,
        agent_key=context.agent_key,
        group_id=group_id,
        financial_year=year,
    )
    csv_bytes = konsern_export.render_consolidated_csv(context.company, rep)
    slug = filename_orgnr(context.company.orgnr, company_id=context.company.id)
    return file_response(
        csv_bytes,
        media_type=CSV_CONTENT_TYPE,
        filename=f"konsernregnskap_{slug}_{year}.csv",
    )


# --- Routes: Mellombalanse (aksjeloven § 8-2a) ------------------------------------------


@router.get(
    "/mellombalanse",
    response_model=MellombalanseResponse,
    summary="Compute interim balance sheet (Mellombalanse, aksjeloven § 8-2a)",
    openapi_extra=KEY_READ,
)
async def get_mellombalanse(
    context: CurrentCompany,
    db: DbSession,
    dato: Annotated[
        date | None, Query(description="Cutoff date YYYY-MM-DD (default today).")
    ] = None,
) -> MellombalanseResponse:
    """Compute interim YTD Resultatregnskap and Balanse per ``dato`` (aksjeloven § 8-2a).

    Also estimates restricted equity (aksjekapital, overkurs) vs. free equity
    (fri egenkapital) for interim dividend planning under aksjeloven § 8-1.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    cutoff = dato or today_in_norway()
    rep = await service.compute_mellombalanse(db, company=context.company, as_of_date=cutoff)
    return MellombalanseResponse(
        company_id=rep.company_id,
        company_name=rep.company_name,
        orgnr=rep.orgnr,
        start_date=rep.start_date,
        as_of_date=rep.as_of_date,
        voucher_count=rep.period.voucher_count,
        last_entry=rep.period.last_entry,
        sum_eiendeler=rep.sum_eiendeler,
        sum_egenkapital=rep.sum_egenkapital,
        bundet_egenkapital=rep.bundet_egenkapital,
        fri_egenkapital_estimat=rep.fri_egenkapital_estimat,
        sum_gjeld=rep.sum_gjeld,
        resultat_ytd=rep.resultat_ytd,
        result_lines=[
            SimpleLineResponse(
                key=ln.key,
                label=ln.label,
                kind=ln.kind.value,
                amount=ln.amount,
                accounts=[
                    AccountFigureResponse(
                        account_number=a.account_number,
                        description=a.description,
                        amount=a.amount,
                    )
                    for a in ln.accounts
                ],
            )
            for ln in rep.period.result_lines
        ],
        balance_lines=[
            SimpleLineResponse(
                key=ln.key,
                label=ln.label,
                kind=ln.kind.value,
                amount=ln.amount,
                accounts=[
                    AccountFigureResponse(
                        account_number=a.account_number,
                        description=a.description,
                        amount=a.amount,
                    )
                    for a in ln.accounts
                ],
            )
            for ln in rep.period.balance_lines
        ],
    )


@router.get(
    "/mellombalanse/pdf",
    summary="Download formal Mellombalanse A4 PDF (aksjeloven § 8-2a)",
    openapi_extra=KEY_READ,
)
async def download_mellombalanse_pdf(
    context: CurrentCompany,
    db: DbSession,
    dato: Annotated[
        date | None, Query(description="Cutoff date YYYY-MM-DD (default today).")
    ] = None,
) -> Response:
    """Download formal Mellombalanse A4 PDF with dividend headroom and board signature lines."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    cutoff = dato or today_in_norway()
    rep = await service.compute_mellombalanse(db, company=context.company, as_of_date=cutoff)
    pdf_bytes = konsern_export.render_mellombalanse_pdf(context.company, rep)
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=(
            f"mellombalanse_{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
            f"_{cutoff.isoformat()}.pdf"
        ),
    )


# --- Routes: RF-1321 (Betalinger til selvstendig næringsdrivende) -----------------------


@router.get(
    "/rf1321",
    response_model=Rf1321Response,
    summary="Summarize annual payments to self-employed contractors (RF-1321)",
    openapi_extra=KEY_READ,
)
async def get_rf1321_summary(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    party_ids: Annotated[list[int] | None, Query()] = None,
) -> Rf1321Response:
    """Summarize net payments (excl. VAT) to suppliers for RF-1321 (skatteforvaltningsloven § 7-10).

    Optional ``party_ids`` filters the list to specific self-employed contractors
    without a fixed place of business.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    rep = await service.compute_rf1321(
        db, company=context.company, financial_year=year, party_ids=party_ids
    )
    return Rf1321Response(
        company_id=rep.company_id,
        financial_year=rep.financial_year,
        contractor_count=rep.contractor_count,
        total_excl_vat=rep.total_excl_vat,
        rows=[
            Rf1321RowResponse(
                party_id=r.party_id,
                party_number=r.party_number,
                name=r.name,
                orgnr=r.orgnr,
                address=r.address,
                total_excl_vat=r.total_excl_vat,
                voucher_count=r.voucher_count,
            )
            for r in rep.rows
        ],
    )


@router.get(
    "/rf1321/xml",
    summary="Download RF-1321 Altinn XML for self-employed contractor payments",
    openapi_extra=KEY_READ,
)
async def download_rf1321_xml(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    party_ids: Annotated[list[int] | None, Query()] = None,
) -> Response:
    """Generate and download RF-1321 XML (payments to self-employed contractors) ready for Altinn
    submission.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    xml_bytes = await service.build_rf1321_xml(
        db, company=context.company, financial_year=year, party_ids=party_ids
    )
    return file_response(
        xml_bytes,
        media_type=XML_CONTENT_TYPE,
        filename=(
            f"rf1321_{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
            f"_{year}.xml"
        ),
    )


# --- Routes: Advanced Tax Schedules -----------------------------------------------------


@router.get(
    "/skatteberegning/{schedule_kind}",
    response_model=ScheduleResponse,
    summary="Read a saved advanced tax schedule",
    openapi_extra=KEY_READ,
)
async def get_advanced_tax_schedule(
    schedule_kind: ScheduleKindPath,
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> ScheduleResponse:
    """Read a saved SkatteFUNN, Konsernbidrag, Rentebegrensning, or DA/ANS
    (`deltakerfastsetting`) tax schedule.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or today_in_norway().year
    row, parsed = await service.get_schedule(
        db, company=context.company, financial_year=year, schedule_kind=schedule_kind
    )
    return ScheduleResponse(
        company_id=context.company.id,
        financial_year=year,
        schedule_kind=schedule_kind.strip().lower(),
        saved=row is not None,
        updated_at=row.updated_at if row is not None else None,
        data=parsed,
    )


@router.put(
    "/skatteberegning/{schedule_kind}",
    response_model=ScheduleResponse,
    summary="Validate, calculate and save an advanced tax schedule",
    openapi_extra=key_write("lagre avansert skatteberegning"),
)
async def save_advanced_tax_schedule(
    schedule_kind: ScheduleKindPath,
    body: SaveScheduleRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ScheduleResponse:
    """Validate, calculate, and store an advanced tax schedule for a financial year.

    Supported ``schedule_kind`` values:
    - ``skattefunn``: 19 % R&D tax credit (max 25 MNOK/yr, 700 kr/hr, 1 850 hrs/person)
    - ``konsernbidrag``: 22 % group contribution calculation + balanced NS 4102 voucher lines
    - ``rentebegrensning``: 25 % tax-EBITDA cap & 25M / 5M NOK threshold (§ 6-41)
    - ``deltakerfastsetting``: DA/ANS partner split of taxable profit, wealth & withdrawals
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row, computed = await service.upsert_schedule(
        db,
        company=context.company,
        user_id=user.id,
        financial_year=body.financial_year,
        schedule_kind=schedule_kind,
        payload=body.payload,
    )
    await db.commit()
    return ScheduleResponse(
        company_id=context.company.id,
        financial_year=row.financial_year,
        schedule_kind=row.schedule_kind,
        saved=True,
        updated_at=row.updated_at,
        data=computed,
    )


@router.post(
    "/skatteberegning/{schedule_kind}/beregn",
    response_model=ScheduleResponse,
    summary="Preview an advanced tax calculation without saving",
    openapi_extra=KEY_PREVIEW,
)
async def preview_advanced_tax_schedule(
    schedule_kind: ScheduleKindPath,
    body: PreviewScheduleRequest,
    context: CurrentCompany,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> ScheduleResponse:
    """Run a stateless calculation preview for an advanced tax schedule without saving."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    kind = schedule_kind.strip().lower()
    computed = avanser_skatt.compute_schedule(kind, body.payload)
    return ScheduleResponse(
        company_id=context.company.id,
        financial_year=aar or today_in_norway().year,
        schedule_kind=kind,
        saved=False,
        updated_at=None,
        data=computed,
    )
