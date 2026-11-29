"""Budgets and budget vs. actual variance API (Tier 3 #35).

``GET    /companies/{company_id}/budsjett``
    List every financial year with a saved budget plus eligible P&L accounts.
``GET    /companies/{company_id}/budsjett/{aar}``
    One financial year's monthly budget lines, totals, and eligible accounts.
``PUT    /companies/{company_id}/budsjett/{aar}``
    Create or update one financial year's budget (monthly or annual split).
``POST   /companies/{company_id}/budsjett/{aar}/kopier-fra-i-fjor``
    Seed ``aar``'s budget from ``aar - 1`` ledger actuals with optional ±%.
``GET    /companies/{company_id}/budsjett/{aar}/avvik``
    Live budget vs. actual comparison (YTD, full year, per month, per NS 4102
    group & account) plus two ``Chart`` specs for ``lib/charts.ts``.
``GET    /companies/{company_id}/budsjett/{aar}/csv``
    Norwegian Excel CSV export (UTF-8 BOM, semicolon, comma decimals, guarded).
``GET    /companies/{company_id}/budsjett/{aar}/pdf``
    Pure-Python A4 landscape PDF budget vs. actual report.
``DELETE /companies/{company_id}/budsjett/{aar}``
    Delete one financial year's budget.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.api.files import file_response
from myntos.domain.analyse.charts import Chart
from myntos.domain.budsjett import export as budget_export
from myntos.domain.budsjett import service as budget_service
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["budsjett"])

YearPath = Annotated[int, Path(ge=2000, le=2100, description="The financial year («budsjettår»).")]
ThroughMonthQuery = Annotated[
    int | None,
    Query(
        ge=1,
        le=12,
        description="Optional cutoff month (1-12) for year-to-date («hittil i år») totals.",
    ),
]


# --- Schemas ------------------------------------------------------------------------


class EligibleAccountResponse(BaseModel):
    account_number: str
    description: str
    side: str
    group_key: str
    group_label: str
    is_active: bool


class BudgetGroupMetaResponse(BaseModel):
    key: str
    label: str
    side: str


class BudgetSummaryResponse(BaseModel):
    year: int
    name: str
    notes: str | None
    inntekter: Decimal
    kostnader: Decimal
    resultat: Decimal
    account_count: int
    updated_at: datetime


class BudgetListResponse(BaseModel):
    company_id: int
    current_year: int
    budgets: list[BudgetSummaryResponse]
    groups: list[BudgetGroupMetaResponse]
    accounts: list[EligibleAccountResponse]


class BudgetRowResponse(BaseModel):
    account_number: str
    description: str
    side: str
    group_key: str
    group_label: str
    maneder: list[Decimal]
    arsbelop: Decimal


class BudgetResponse(BaseModel):
    company_id: int
    year: int
    name: str
    notes: str | None
    created_at: datetime
    updated_at: datetime
    rows: list[BudgetRowResponse]
    monthly_inntekter: list[Decimal]
    monthly_kostnader: list[Decimal]
    monthly_resultat: list[Decimal]
    total_inntekter: Decimal
    total_kostnader: Decimal
    total_resultat: Decimal
    accounts: list[EligibleAccountResponse]


class BudgetLinePayload(BaseModel):
    #: Target P&L account number (3000-8299). Provide either this or ``gruppe``.
    account_number: str | None = Field(default=None, max_length=32)
    #: Target NS 4102 group key (e.g. ``salgsinntekter``, ``varekostnad``).
    gruppe: str | None = Field(default=None, max_length=64)
    #: Monthly amounts keyed by month number 1..12 (or omit and use ``arsbelop``).
    maneder: dict[int, Decimal] | None = None
    #: Annual total split evenly across 12 months (exact remainder in December).
    arsbelop: Decimal | None = None

    def to_domain(self) -> budget_service.BudgetLineInput:
        return budget_service.BudgetLineInput(
            account_number=self.account_number,
            group_key=self.gruppe,
            months=self.maneder,
            annual_amount=self.arsbelop,
        )


class UpsertBudgetPayload(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)
    lines: list[BudgetLinePayload] = Field(default_factory=list, max_length=500)


class CopyPriorYearPayload(BaseModel):
    justering_prosent: Decimal = Field(
        default=Decimal("0"),
        ge=budget_service.MIN_ADJUSTMENT_PERCENT,
        le=budget_service.MAX_ADJUSTMENT_PERCENT,
    )
    name: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)


class VarianceFigureResponse(BaseModel):
    budsjett: Decimal
    regnskap: Decimal
    avvik_kr: Decimal
    avvik_prosent: Decimal | None
    gunstig: bool


class VarianceTotalsResponse(BaseModel):
    inntekter: VarianceFigureResponse
    kostnader: VarianceFigureResponse
    resultat: VarianceFigureResponse


class MonthlyVarianceResponse(BaseModel):
    maned: int
    label: str
    inntekter: VarianceFigureResponse
    kostnader: VarianceFigureResponse
    resultat: VarianceFigureResponse


class AccountVarianceResponse(BaseModel):
    account_number: str
    description: str
    side: str
    group_key: str
    hittil: VarianceFigureResponse
    ar: VarianceFigureResponse
    maneder: list[VarianceFigureResponse]


class GroupVarianceResponse(BaseModel):
    key: str
    label: str
    side: str
    hittil: VarianceFigureResponse
    ar: VarianceFigureResponse
    maneder: list[VarianceFigureResponse]
    kontoer: list[AccountVarianceResponse]


class BudgetComparisonResponse(BaseModel):
    company_id: int
    year: int
    name: str
    notes: str | None
    tom_maned: int
    hittil: VarianceTotalsResponse
    ar: VarianceTotalsResponse
    maneder: list[MonthlyVarianceResponse]
    grupper: list[GroupVarianceResponse]
    diagrammer: list[Chart]


# --- Serialisers --------------------------------------------------------------------


def _account_resp(a: budget_service.EligibleAccount) -> EligibleAccountResponse:
    return EligibleAccountResponse(
        account_number=a.account_number,
        description=a.description,
        side=a.side,
        group_key=a.group_key,
        group_label=a.group_label,
        is_active=a.is_active,
    )


def _budget_resp(company_id: int, view: budget_service.BudgetView) -> BudgetResponse:
    return BudgetResponse(
        company_id=company_id,
        year=view.year,
        name=view.name,
        notes=view.notes,
        created_at=view.created_at,
        updated_at=view.updated_at,
        rows=[
            BudgetRowResponse(
                account_number=r.account_number,
                description=r.description,
                side=r.side,
                group_key=r.group_key,
                group_label=r.group_label,
                maneder=list(r.months),
                arsbelop=r.annual_total,
            )
            for r in view.rows
        ],
        monthly_inntekter=list(view.monthly_inntekter),
        monthly_kostnader=list(view.monthly_kostnader),
        monthly_resultat=list(view.monthly_resultat),
        total_inntekter=view.total_inntekter,
        total_kostnader=view.total_kostnader,
        total_resultat=view.total_resultat,
        accounts=[_account_resp(a) for a in view.eligible_accounts],
    )


def _var_resp(fig: budget_service.VarianceFigure) -> VarianceFigureResponse:
    return VarianceFigureResponse(
        budsjett=fig.budsjett,
        regnskap=fig.regnskap,
        avvik_kr=fig.avvik_kr,
        avvik_prosent=fig.avvik_prosent,
        gunstig=fig.gunstig,
    )


def _totals_resp(t: budget_service.VarianceTotals) -> VarianceTotalsResponse:
    return VarianceTotalsResponse(
        inntekter=_var_resp(t.inntekter),
        kostnader=_var_resp(t.kostnader),
        resultat=_var_resp(t.resultat),
    )


def _comparison_resp(
    company_id: int, comp: budget_service.BudgetComparison
) -> BudgetComparisonResponse:
    return BudgetComparisonResponse(
        company_id=company_id,
        year=comp.year,
        name=comp.name,
        notes=comp.notes,
        tom_maned=comp.ytd_month,
        hittil=_totals_resp(comp.ytd),
        ar=_totals_resp(comp.ar),
        maneder=[
            MonthlyVarianceResponse(
                maned=m.month,
                label=m.label,
                inntekter=_var_resp(m.inntekter),
                kostnader=_var_resp(m.kostnader),
                resultat=_var_resp(m.resultat),
            )
            for m in comp.months
        ],
        grupper=[
            GroupVarianceResponse(
                key=g.key,
                label=g.label,
                side=g.side,
                hittil=_var_resp(g.ytd),
                ar=_var_resp(g.ar),
                maneder=[_var_resp(mv) for mv in g.months],
                kontoer=[
                    AccountVarianceResponse(
                        account_number=a.account_number,
                        description=a.description,
                        side=a.side,
                        group_key=a.group_key,
                        hittil=_var_resp(a.ytd),
                        ar=_var_resp(a.ar),
                        maneder=[_var_resp(mv) for mv in a.months],
                    )
                    for a in g.accounts
                ],
            )
            for g in comp.groups
        ],
        diagrammer=list(comp.charts),
    )


# --- Routes -------------------------------------------------------------------------


@router.get("/companies/{company_id}/budsjett", openapi_extra=KEY_READ)
async def list_company_budgets(context: CurrentCompany, db: DbSession) -> BudgetListResponse:
    """List every saved annual budget («budsjett») for this company plus eligible accounts.

    Returns each financial year that has a saved budget (with annual budgeted
    income, costs, result before tax, and account count), the canonical NS 4102
    income-statement groups (``groups``), and the company's eligible P&L
    accounts (``accounts``, classes 3-8 excluding 83-89 tax and disposition).

    Sign convention: positive amounts mean expected income on ``inntekt``
    accounts and expected cost on ``kostnad`` accounts (matching ``/analyse/``).

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items, accounts = await budget_service.list_budgets(db, company=context.company)
    return BudgetListResponse(
        company_id=context.company.id,
        current_year=budget_service.today_in_norway().year,
        budgets=[
            BudgetSummaryResponse(
                year=i.year,
                name=i.name,
                notes=i.notes,
                inntekter=i.inntekter,
                kostnader=i.kostnader,
                resultat=i.resultat,
                account_count=i.account_count,
                updated_at=i.updated_at,
            )
            for i in items
        ],
        groups=[
            BudgetGroupMetaResponse(key=k, label=lbl, side=side)
            for k, lbl, side, _ in budget_service.PL_GROUPS
        ],
        accounts=[_account_resp(a) for a in accounts],
    )


@router.get("/companies/{company_id}/budsjett/{aar}", openapi_extra=KEY_READ)
async def get_company_budget(
    aar: YearPath, context: CurrentCompany, db: DbSession
) -> BudgetResponse:
    """Read one financial year's saved budget («budsjett») with monthly amounts per account.

    Returns every budgeted account with its 12 monthly decimal amounts
    (January through December) and annual sum, monthly and annual totals for
    income, costs, and result before tax, plus the company's eligible P&L
    accounts.

    Refusals: 404 ``budget_not_found`` when no budget has been saved for
    ``aar``; 422 ``invalid_budget`` for a year outside 2000-2100.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await budget_service.get_budget(db, company=context.company, year=aar)
    return _budget_resp(context.company.id, view)


@router.put(
    "/companies/{company_id}/budsjett/{aar}",
    openapi_extra=key_write("lagre eller oppdatere budsjettet"),
)
async def upsert_company_budget(
    aar: YearPath,
    payload: UpsertBudgetPayload,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> BudgetResponse:
    """Create or replace a financial year's budget («lagre budsjett»).

    Each item in ``lines`` targets either a specific P&L ``account_number``
    (e.g. ``"3000"``, ``"6300"``) or an NS 4102 ``gruppe`` key (e.g.
    ``"salgsinntekter"``, ``"varekostnad"``), and supplies either:

    - ``maneder``: a mapping ``{"1": "50000.00", ..., "12": "50000.00"}``
      (missing months default to ``"0.00"``), OR
    - ``arsbelop``: an annual decimal string split evenly across all 12 months
      with any øre remainder placed in December so the 12 months sum to the
      exact annual amount.

    Amounts are positive for expected income on ``inntekt`` accounts and
    positive for expected expense on ``kostnad`` accounts. Send amounts as
    decimal strings, never floats. Replaces any existing lines for ``aar``.

    Refusals: 422 ``invalid_budget`` for an unknown or balance-sheet account,
    accounts 83-89 (tax/disposition), duplicate accounts, invalid month numbers,
    or specifying both ``maneder`` and ``arsbelop`` on the same line.
    Needs ``ledger:write``. For a key it needs ``write`` and may answer 202
    ``approval_pending``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await budget_service.upsert_budget(
        db,
        company=context.company,
        year=aar,
        name=payload.name,
        notes=payload.notes,
        lines=[item.to_domain() for item in payload.lines],
        user_id=user.id,
    )
    return _budget_resp(context.company.id, view)


@router.post(
    "/companies/{company_id}/budsjett/{aar}/kopier-fra-i-fjor",
    openapi_extra=key_write("kopiere budsjettet fra fjorårets regnskap"),
)
async def seed_budget_from_prior_year(
    aar: YearPath,
    payload: CopyPriorYearPayload,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> BudgetResponse:
    """Create or replace ``aar``'s budget from ``aar - 1`` ledger actuals («kopier fra i fjor»).

    Copies actual monthly posted income and costs from ``aar - 1`` per account
    (excluding opening ``IB``, closing ``AVS``, and tax/disposition accounts
    83-89, matching ``/analyse/``) and scales every monthly amount by
    ``justering_prosent`` (for example ``"5.0"`` for +5 % or ``"-10.0"`` for
    -10 %). Replaces any existing budget lines for ``aar``.

    Refusals: 409 ``no_prior_year_data`` when ``aar - 1`` has no posted income
    or cost lines in Myntos; 422 ``invalid_budget`` for invalid year or
    percentage outside -100 to 1000.
    Needs ``ledger:write``. For a key it needs ``write`` and may answer 202
    ``approval_pending``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await budget_service.copy_from_prior_year(
        db,
        company=context.company,
        year=aar,
        adjustment_percent=payload.justering_prosent,
        name=payload.name,
        notes=payload.notes,
        user_id=user.id,
    )
    return _budget_resp(context.company.id, view)


@router.get("/companies/{company_id}/budsjett/{aar}/avvik", openapi_extra=KEY_READ)
async def budget_vs_actual(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    tom_maned: ThroughMonthQuery = None,
) -> BudgetComparisonResponse:
    """Live budget vs. actual variance («budsjett mot regnskap») for one year.

    Compares the saved budget for ``aar`` against actual posted ledger income
    and costs (excluding ``IB``, ``AVS``, and accounts 83-89) across:

    - ``hittil``: year-to-date totals through ``tom_maned`` (defaults to the
      current month for the current year, 12 for past years, 0 for future years).
    - ``ar``: full-year totals (months 1-12).
    - ``maneder``: monthly income, costs, and result before tax for all 12 months.
    - ``grupper``: NS 4102 P&L groups with child ``kontoer`` (including accounts
      that have actuals even if not budgeted).
    - ``diagrammer``: two ``Chart`` specs (monthly budgeted vs. actual income
      and costs) ready for ``lib/charts.ts``.

    Variance sign: ``avvik_kr = regnskap - budsjett``. For income and result,
    positive ``avvik_kr`` is favorable (``gunstig: true``); for costs, negative
    or zero ``avvik_kr`` is favorable (spent less than or equal to budget).
    ``avvik_prosent`` is ``null`` when ``budsjett`` is 0.

    Refusals: 404 ``budget_not_found`` when no budget exists for ``aar``.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    comp = await budget_service.compare_budget_vs_actual(
        db, company=context.company, year=aar, through_month=tom_maned
    )
    return _comparison_resp(context.company.id, comp)


@router.get("/companies/{company_id}/budsjett/{aar}/csv", openapi_extra=KEY_READ)
async def budget_vs_actual_csv(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    tom_maned: ThroughMonthQuery = None,
) -> Response:
    """Download budget vs. actual variance for ``aar`` as Norwegian Excel CSV.

    UTF-8 with BOM, semicolon delimiter, comma decimal separator, CRLF endings,
    and spreadsheet formula-injection protection on free-text columns.
    Refusals: 404 ``budget_not_found``. Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    comp = await budget_service.compare_budget_vs_actual(
        db, company=context.company, year=aar, through_month=tom_maned
    )
    content = budget_export.render_budget_csv(context.company, comp)
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename=f"budsjett-{context.company.orgnr}-{aar}.csv",
        disposition="attachment",
        fallback="budsjett.csv",
    )


@router.get("/companies/{company_id}/budsjett/{aar}/pdf", openapi_extra=KEY_READ)
async def budget_vs_actual_pdf(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    tom_maned: ThroughMonthQuery = None,
) -> Response:
    """Download budget vs. actual variance for ``aar`` as a printable A4 landscape PDF.

    Includes summary KPIs, NS 4102 group and account variance table (YTD and
    full year), and 12-month comparison table. Refusals: 404
    ``budget_not_found``. Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    comp = await budget_service.compare_budget_vs_actual(
        db, company=context.company, year=aar, through_month=tom_maned
    )
    content = budget_export.render_budget_pdf(context.company, comp)
    return file_response(
        content,
        media_type="application/pdf",
        filename=f"budsjett-{context.company.orgnr}-{aar}.pdf",
        disposition="attachment",
        fallback="budsjett.pdf",
    )


@router.delete(
    "/companies/{company_id}/budsjett/{aar}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette budsjettet"),
)
async def delete_company_budget(aar: YearPath, context: CurrentCompany, db: DbSession) -> Response:
    """Delete the saved budget for ``aar`` («slett budsjett»).

    Budgets are planning records, not statutory posted vouchers, so deleting
    one leaves the accounting ledger untouched. Refusals: 404
    ``budget_not_found``. Needs ``ledger:write``; for a key it needs ``write``
    and may answer 202 ``approval_pending``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await budget_service.delete_budget(db, company=context.company, year=aar)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
