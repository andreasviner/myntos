"""Budgets, scenarios, dimension budgets, balance/liquidity budgets & variance API.

``GET    /companies/{company_id}/budsjett``
    List every saved budget (year, scenario, budget_kind, dimension) plus
    eligible accounts, groups, and company dimensions.
``GET    /companies/{company_id}/budsjett/{aar}/scenarier``
    Side-by-side comparison of every saved scenario for ``aar`` against actuals.
``GET    /companies/{company_id}/budsjett/{aar}``
    One scoped budget's monthly lines, totals, and eligible accounts.
``PUT    /companies/{company_id}/budsjett/{aar}``
    Create or update one budget (year, scenario, budget_kind, dimension).
``POST   /companies/{company_id}/budsjett/{aar}/kopier-fra-i-fjor``
    Seed a budget from ``aar - 1`` ledger actuals (matching kind & dimension)
    with optional +/- %.
``GET    /companies/{company_id}/budsjett/{aar}/avvik``
    Live budget vs. actual comparison (YTD, full year, monthly, NS 4102 groups,
    accounts) plus two ``Chart`` specs for ``lib/charts.ts``.
``GET    /companies/{company_id}/budsjett/{aar}/csv``
    Norwegian Excel CSV export (UTF-8 BOM, semicolon, comma decimals, guarded).
``GET    /companies/{company_id}/budsjett/{aar}/pdf``
    Pure-Python A4 landscape PDF budget vs. actual report.
``DELETE /companies/{company_id}/budsjett/{aar}``
    Delete one scoped budget.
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
from myntos.core.formatting import filename_orgnr
from myntos.domain.analyse.charts import Chart
from myntos.domain.budsjett import export as budget_export
from myntos.domain.budsjett import service as budget_service
from myntos.domain.budsjett.models import DEFAULT_SCENARIO, BudgetKind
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
ScenarioQuery = Annotated[
    str,
    Query(
        max_length=budget_service.MAX_SCENARIO_LEN,
        description="Budget scenario name (defaults to «Hovedbudsjett»).",
    ),
]
BudgetKindQuery = Annotated[
    BudgetKind,
    Query(
        description="Budget kind: «resultat» (P&L 3000-8299), «balanse» (1000-2999), "
        "or «likviditet» (1000-8299 cash-flow).",
    ),
]
OptionalBudgetKindQuery = Annotated[
    BudgetKind | None,
    Query(description="Optional filter on budget kind (resultat, balanse, likviditet)."),
]
DimensionValueQuery = Annotated[
    int | None,
    Query(
        ge=1,
        description="Optional DimensionValue id (avdeling/prosjekt/driftsgren) scoping the budget.",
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


class BudgetDimensionOptionResponse(BaseModel):
    id: int
    dimension_code: str
    dimension_name: str
    value: str
    description: str
    label: str
    is_active: bool


class BudgetSummaryResponse(BaseModel):
    id: int
    year: int
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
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
    budget_kind: BudgetKind
    budgets: list[BudgetSummaryResponse]
    groups: list[BudgetGroupMetaResponse]
    accounts: list[EligibleAccountResponse]
    dimensions: list[BudgetDimensionOptionResponse]


class BudgetRowResponse(BaseModel):
    account_number: str
    description: str
    side: str
    group_key: str
    group_label: str
    maneder: list[Decimal]
    arsbelop: Decimal


class BudgetResponse(BaseModel):
    id: int
    company_id: int
    year: int
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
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
    #: Target account number (3000-8299 resultat, 1000-2999 balanse, 1000-8299 likviditet).
    account_number: str | None = Field(default=None, max_length=32)
    #: Target NS 4102 group key (e.g. ``salgsinntekter``, ``varekostnad``, ``bankinnskudd``).
    gruppe: str | None = Field(default=None, max_length=64)
    #: Monthly amounts keyed by month number 1..12 (or omit and use ``arsbelop``).
    maneder: dict[int, Decimal] | None = None
    #: Annual total (split across 12 months for flow budgets; ending balance for balanse).
    arsbelop: Decimal | None = None

    def to_domain(self) -> budget_service.BudgetLineInput:
        return budget_service.BudgetLineInput(
            account_number=self.account_number,
            group_key=self.gruppe,
            months=self.maneder,
            annual_amount=self.arsbelop,
        )


class UpsertBudgetPayload(BaseModel):
    scenario: str | None = Field(default=None, max_length=budget_service.MAX_SCENARIO_LEN)
    budget_kind: BudgetKind | None = None
    dimension_value_id: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)
    lines: list[BudgetLinePayload] = Field(default_factory=list, max_length=500)


class CopyPriorYearPayload(BaseModel):
    scenario: str | None = Field(default=None, max_length=budget_service.MAX_SCENARIO_LEN)
    budget_kind: BudgetKind | None = None
    dimension_value_id: int | None = Field(default=None, ge=1)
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
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
    name: str
    notes: str | None
    tom_maned: int
    hittil: VarianceTotalsResponse
    ar: VarianceTotalsResponse
    maneder: list[MonthlyVarianceResponse]
    grupper: list[GroupVarianceResponse]
    diagrammer: list[Chart]


class ScenarioComparisonItemResponse(BaseModel):
    budget_id: int
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
    name: str
    notes: str | None
    monthly_inntekter: list[Decimal]
    monthly_kostnader: list[Decimal]
    monthly_resultat: list[Decimal]
    total_inntekter: Decimal
    total_kostnader: Decimal
    total_resultat: Decimal
    hittil: VarianceTotalsResponse
    ar: VarianceTotalsResponse


class ScenarioComparisonResponse(BaseModel):
    company_id: int
    year: int
    tom_maned: int
    scenarier: list[ScenarioComparisonItemResponse]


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
        id=view.id,
        company_id=company_id,
        year=view.year,
        scenario=view.scenario,
        budget_kind=view.budget_kind,
        dimension_value_id=view.dimension_value_id,
        dimension_label=view.dimension_label,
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
        scenario=comp.scenario,
        budget_kind=comp.budget_kind,
        dimension_value_id=comp.dimension_value_id,
        dimension_label=comp.dimension_label,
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
async def list_company_budgets(
    context: CurrentCompany,
    db: DbSession,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
) -> BudgetListResponse:
    """List every saved budget (years, scenarios, kinds, dimensions) plus eligible accounts.

    Returns every saved budget across all financial years, scenarios (default
    ``Hovedbudsjett``), budget kinds (``resultat``, ``balanse``, ``likviditet``),
    and optional dimension scopes (department/project/driftsgren).

    Pass ``?budget_kind=balanse`` to receive balance-sheet accounts (1000-2999)
    and groups, or ``?budget_kind=likviditet`` for combined cash-flow accounts
    (1000-8299). Defaults to ``resultat`` (P&L 3000-8299 excluding 83-89).

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items, accounts = await budget_service.list_budgets(
        db, company=context.company, budget_kind=budget_kind
    )
    dims = await budget_service.list_dimension_options(db, company=context.company)
    return BudgetListResponse(
        company_id=context.company.id,
        current_year=budget_service.today_in_norway().year,
        budget_kind=budget_kind,
        budgets=[
            BudgetSummaryResponse(
                id=i.id,
                year=i.year,
                scenario=i.scenario,
                budget_kind=i.budget_kind,
                dimension_value_id=i.dimension_value_id,
                dimension_label=i.dimension_label,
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
            for k, lbl, side, _ in budget_service.groups_for_kind(budget_kind)
        ],
        accounts=[_account_resp(a) for a in accounts],
        dimensions=[
            BudgetDimensionOptionResponse(
                id=d.id,
                dimension_code=d.dimension_code,
                dimension_name=d.dimension_name,
                value=d.value,
                description=d.description,
                label=d.label,
                is_active=d.is_active,
            )
            for d in dims
        ],
    )


@router.get(
    "/companies/{company_id}/budsjett/{aar}/scenarier",
    summary="Compare all saved budget scenarios for a financial year",
    openapi_extra=KEY_READ,
)
async def compare_company_budget_scenarios(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    budget_kind: OptionalBudgetKindQuery = None,
    dimension_value_id: DimensionValueQuery = None,
    tom_maned: ThroughMonthQuery = None,
) -> ScenarioComparisonResponse:
    """Compare every saved budget scenario for ``aar`` side by side against actuals.

    Returns each matching scenario (for example ``Hovedbudsjett``,
    ``Optimistisk``, ``Konservativt``, or department-specific budgets) with its
    12 monthly totals, annual totals, and live YTD/full-year actual variance.
    Filter optionally by ``budget_kind``, ``dimension_value_id``, or
    ``tom_maned``.

    Refusals: 404 ``dimension_not_found``, 422 ``invalid_budget``.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await budget_service.compare_scenarios(
        db,
        company=context.company,
        year=aar,
        budget_kind=budget_kind,
        dimension_value_id=dimension_value_id,
        through_month=tom_maned,
    )
    return ScenarioComparisonResponse(
        company_id=context.company.id,
        year=view.year,
        tom_maned=view.ytd_month,
        scenarier=[
            ScenarioComparisonItemResponse(
                budget_id=s.budget_id,
                scenario=s.scenario,
                budget_kind=s.budget_kind,
                dimension_value_id=s.dimension_value_id,
                dimension_label=s.dimension_label,
                name=s.name,
                notes=s.notes,
                monthly_inntekter=list(s.monthly_inntekter),
                monthly_kostnader=list(s.monthly_kostnader),
                monthly_resultat=list(s.monthly_resultat),
                total_inntekter=s.total_inntekter,
                total_kostnader=s.total_kostnader,
                total_resultat=s.total_resultat,
                hittil=_totals_resp(s.ytd),
                ar=_totals_resp(s.ar),
            )
            for s in view.scenarios
        ],
    )


@router.get("/companies/{company_id}/budsjett/{aar}", openapi_extra=KEY_READ)
async def get_company_budget(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    scenario: ScenarioQuery = DEFAULT_SCENARIO,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
    dimension_value_id: DimensionValueQuery = None,
) -> BudgetResponse:
    """Read one saved budget for ``aar`` with monthly amounts per account.

    Select a specific scenario, budget kind (``resultat``, ``balanse``,
    ``likviditet``), or dimension (``dimension_value_id``) via query parameters;
    omitting them returns the default ``Hovedbudsjett`` (``resultat``, whole
    company).

    Refusals: 404 ``budget_not_found`` / ``dimension_not_found``; 422
    ``invalid_budget``. Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await budget_service.get_budget(
        db,
        company=context.company,
        year=aar,
        scenario=scenario,
        budget_kind=budget_kind,
        dimension_value_id=dimension_value_id,
    )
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
    scenario: ScenarioQuery = DEFAULT_SCENARIO,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
    dimension_value_id: DimensionValueQuery = None,
) -> BudgetResponse:
    """Create or replace a budget («lagre budsjett») for ``aar``.

    Supports multiple scenarios per year (``scenario``, default
    ``"Hovedbudsjett"``), three budget kinds (``budget_kind``: ``resultat`` for
    P&L 3000-8299, ``balanse`` for balance-sheet ending balances 1000-2999,
    ``likviditet`` for combined cash-flow 1000-8299), and optional per-department
    or per-project scoping via ``dimension_value_id``. Scope fields can be
    passed in the JSON body or as query parameters (body takes precedence).

    Each item in ``lines`` targets either ``account_number`` or an NS 4102
    ``gruppe`` key, and supplies either ``maneder`` (``{"1": "50000.00", ...}``)
    or ``arsbelop`` (split across 12 months with øre remainder in December for
    ``resultat``/``likviditet``, or uniform ending balance target for
    ``balanse``). Send amounts as decimal strings, never floats.

    Refusals: 404 ``dimension_not_found``, 422 ``invalid_budget``.
    Needs ``ledger:write``. For a key it needs ``write`` and may answer 202
    ``approval_pending``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    eff_scenario = payload.scenario if payload.scenario is not None else scenario
    eff_kind = payload.budget_kind if payload.budget_kind is not None else budget_kind
    eff_dim = (
        payload.dimension_value_id if payload.dimension_value_id is not None else dimension_value_id
    )
    view = await budget_service.upsert_budget(
        db,
        company=context.company,
        year=aar,
        name=payload.name,
        notes=payload.notes,
        lines=[item.to_domain() for item in payload.lines],
        user_id=user.id,
        scenario=eff_scenario,
        budget_kind=eff_kind,
        dimension_value_id=eff_dim,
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
    scenario: ScenarioQuery = DEFAULT_SCENARIO,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
    dimension_value_id: DimensionValueQuery = None,
) -> BudgetResponse:
    """Create or replace a budget from ``aar - 1`` ledger actuals («kopier fra i fjor»).

    Copies actual monthly figures from ``aar - 1`` matching ``budget_kind`` and
    optional ``dimension_value_id``, scaling every amount by
    ``justering_prosent`` (for example ``"5.0"`` for +5 % or ``"-10.0"`` for
    -10 %). Replaces any existing lines for that ``(year, scenario, kind,
    dimension)`` scope.

    Refusals: 404 ``dimension_not_found``, 409 ``no_prior_year_data``, 422
    ``invalid_budget``. Needs ``ledger:write``. For a key it needs ``write``
    and may answer 202 ``approval_pending``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    eff_scenario = payload.scenario if payload.scenario is not None else scenario
    eff_kind = payload.budget_kind if payload.budget_kind is not None else budget_kind
    eff_dim = (
        payload.dimension_value_id if payload.dimension_value_id is not None else dimension_value_id
    )
    view = await budget_service.copy_from_prior_year(
        db,
        company=context.company,
        year=aar,
        adjustment_percent=payload.justering_prosent,
        name=payload.name,
        notes=payload.notes,
        user_id=user.id,
        scenario=eff_scenario,
        budget_kind=eff_kind,
        dimension_value_id=eff_dim,
    )
    return _budget_resp(context.company.id, view)


@router.get("/companies/{company_id}/budsjett/{aar}/avvik", openapi_extra=KEY_READ)
async def budget_vs_actual(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    tom_maned: ThroughMonthQuery = None,
    scenario: ScenarioQuery = DEFAULT_SCENARIO,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
    dimension_value_id: DimensionValueQuery = None,
) -> BudgetComparisonResponse:
    """Live budget vs. actual variance («budsjett mot regnskap») for one scoped budget.

    Compares the saved budget for ``(aar, scenario, budget_kind,
    dimension_value_id)`` against posted ledger actuals:

    - For ``resultat``: operating P&L flows (3000-8299, excl. IB/AVS/83-89).
    - For ``balanse``: cumulative month-end balances on classes 1000-2999
      (including IB opening balances).
    - For ``likviditet``: monthly cash-flow movements on classes 1000-8299
      (excl. IB/AVS/83-89).
    - When ``dimension_value_id`` is set, actuals are filtered strictly to lines
      allocated to that department/project/driftsgren.

    Refusals: 404 ``budget_not_found`` / ``dimension_not_found``.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    comp = await budget_service.compare_budget_vs_actual(
        db,
        company=context.company,
        year=aar,
        through_month=tom_maned,
        scenario=scenario,
        budget_kind=budget_kind,
        dimension_value_id=dimension_value_id,
    )
    return _comparison_resp(context.company.id, comp)


@router.get("/companies/{company_id}/budsjett/{aar}/csv", openapi_extra=KEY_READ)
async def budget_vs_actual_csv(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    tom_maned: ThroughMonthQuery = None,
    scenario: ScenarioQuery = DEFAULT_SCENARIO,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
    dimension_value_id: DimensionValueQuery = None,
) -> Response:
    """Download budget vs. actual variance as Norwegian Excel CSV.

    UTF-8 with BOM, semicolon delimiter, comma decimal separator, CRLF endings,
    and spreadsheet formula-injection protection on free-text columns.
    Refusals: 404 ``budget_not_found`` / ``dimension_not_found``.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    comp = await budget_service.compare_budget_vs_actual(
        db,
        company=context.company,
        year=aar,
        through_month=tom_maned,
        scenario=scenario,
        budget_kind=budget_kind,
        dimension_value_id=dimension_value_id,
    )
    content = budget_export.render_budget_csv(context.company, comp)
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename=(
            f"budsjett-{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
            f"-{aar}.csv"
        ),
        disposition="attachment",
        fallback="budsjett.csv",
    )


@router.get("/companies/{company_id}/budsjett/{aar}/pdf", openapi_extra=KEY_READ)
async def budget_vs_actual_pdf(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    tom_maned: ThroughMonthQuery = None,
    scenario: ScenarioQuery = DEFAULT_SCENARIO,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
    dimension_value_id: DimensionValueQuery = None,
) -> Response:
    """Download budget vs. actual variance as a printable A4 landscape PDF.

    Includes summary KPIs, NS 4102 group and account variance table (YTD and
    full year), and 12-month comparison table.
    Refusals: 404 ``budget_not_found`` / ``dimension_not_found``.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    comp = await budget_service.compare_budget_vs_actual(
        db,
        company=context.company,
        year=aar,
        through_month=tom_maned,
        scenario=scenario,
        budget_kind=budget_kind,
        dimension_value_id=dimension_value_id,
    )
    content = budget_export.render_budget_pdf(context.company, comp)
    return file_response(
        content,
        media_type="application/pdf",
        filename=(
            f"budsjett-{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
            f"-{aar}.pdf"
        ),
        disposition="attachment",
        fallback="budsjett.pdf",
    )


@router.delete(
    "/companies/{company_id}/budsjett/{aar}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette budsjettet"),
)
async def delete_company_budget(
    aar: YearPath,
    context: CurrentCompany,
    db: DbSession,
    scenario: ScenarioQuery = DEFAULT_SCENARIO,
    budget_kind: BudgetKindQuery = BudgetKind.RESULTAT,
    dimension_value_id: DimensionValueQuery = None,
) -> Response:
    """Delete one saved budget («slett budsjett»).

    Budgets are planning records, not statutory posted vouchers, so deleting
    one leaves the accounting ledger untouched. Refusals: 404
    ``budget_not_found`` / ``dimension_not_found``. Needs ``ledger:write``; for
    a key it needs ``write`` and may answer 202 ``approval_pending``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await budget_service.delete_budget(
        db,
        company=context.company,
        year=aar,
        scenario=scenario,
        budget_kind=budget_kind,
        dimension_value_id=dimension_value_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
