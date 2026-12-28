"""Project CRUD, profitability, invoicing, and member access routes."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.security import is_portal_origin
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.timer import prosjekt as prosjekt_service
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.duration import format_duration

from .helpers import _profitability_response, _project_response
from .schemas import (
    BillMilestoneRequest,
    BillMilestoneResponse,
    CreateProjectRequest,
    InvoiceProjectRequest,
    InvoiceProjectResponse,
    ProjectAccessResponse,
    ProjectMemberResponse,
    ProjectProfitabilityResponse,
    ProjectResponse,
    ProjectSummaryResponse,
    SetProjectAccessRequest,
    UpdateProjectRequest,
)

router = APIRouter(tags=["timer"])


def _portal_project_response(item: ProjectResponse) -> ProjectResponse:
    """Minimal non-financial project projection for separated portal origins (SEC-31)."""
    zero = Decimal("0.00")
    return ProjectResponse(
        id=item.id,
        company_id=item.company_id,
        code=item.code,
        name=item.name,
        party_id=None,
        party_name=None,
        dimension_value_id=None,
        dimension_label=None,
        default_hourly_rate=zero,
        default_tax_code="",
        budget_hours=None,
        billing_type="",
        fixed_price_amount=None,
        budget_amount_nok=None,
        parent_project_id=None,
        parent_project_code=None,
        progress_percent=zero,
        active=item.active,
        restrict_members=item.restrict_members,
        created_at=item.created_at,
        summary=ProjectSummaryResponse(
            total_hours=zero,
            billable_hours=zero,
            unbilled_hours=zero,
            billed_hours=zero,
            unbilled_hours_amount=zero,
            unbilled_expenses_total=zero,
            unbilled_amount=zero,
            budget_hours_remaining=None,
            unbilled_entry_count=0,
            unbilled_expense_count=0,
        ),
    )


@router.get("/companies/{company_id}/timer/prosjekter", openapi_extra=KEY_READ)
async def list_prosjekter(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> list[ProjectResponse]:
    """List the company's time-tracking projects (prosjekter) with live billing summaries.

    Each project carries its optional customer link (``party_id``), optional
    accounting dimension link (``dimension_value_id``), billing mode
    (``timepris`` or ``fastpris``), fixed-price contract amount, NOK cost
    budget, optional parent project link for sub-projects, completion progress
    percentage, default hourly rate in NOK ex VAT, default sales VAT code,
    optional hour budget, and a derived ``summary`` with total hours, billable
    hours, unbilled hours, billed hours, unbilled amount, remaining budget
    hours, and unbilled rebill outlays.

    Pass ``active_only=true`` to hide deactivated projects. Requires
    ``ledger:read``. From separated portal origins (``timelister.myntos.no``),
    requires ``ledger:close`` and strips customer, rate, budget, and unbilled
    NOK figures (SEC-31).
    """
    if is_portal_origin(request):
        require_permission(context.membership.role, Permission.LEDGER_CLOSE)
        items = await timer_service.list_projects(
            db, company=context.company, active_only=active_only
        )
        return [_portal_project_response(_project_response(item)) for item in items]
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await timer_service.list_projects(db, company=context.company, active_only=active_only)
    return [_project_response(item) for item in items]


@router.post(
    "/companies/{company_id}/timer/prosjekter",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette et prosjekt for timeregistrering"),
)
async def create_prosjekt(
    payload: CreateProjectRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ProjectResponse:
    """Create a project (prosjekt) for tracking hours, profitability, budgets, and customer billing.

    Changes nothing in the general ledger. ``code`` is unique per company and
    auto-generated (``P-001``, ``P-002``, ...) when omitted. ``party_id`` must
    name a customer (``kunde``) in this company when supplied,
    ``dimension_value_id`` optionally ties the project to a SAF-T analysis
    dimension value in this company (allowing posted GL cost vouchers tagged
    with that dimension to feed into project profitability), and
    ``parent_project_id`` optionally nests this project under a parent project.
    Set ``billing_type="fastpris"`` with ``fixed_price_amount`` and
    ``progress_percent`` for Norwegian fixed-price project accounting (NRS 2)
    and ``a-konto`` milestone invoicing.

    Refusals: 404 ``party_not_found``, ``dimension_not_found``, or
    ``project_not_found`` when a linked record is not in this company; 409
    ``duplicate_project_code`` when ``code`` is already taken; 422
    ``invalid_timer_data`` for invalid rate, budget, billing type, tax code,
    or a non-customer party. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    overview = await timer_service.create_project(
        db,
        company=context.company,
        user=user,
        code=payload.code,
        name=payload.name,
        party_id=payload.party_id,
        dimension_value_id=payload.dimension_value_id,
        default_hourly_rate=payload.default_hourly_rate,
        default_tax_code=payload.default_tax_code,
        budget_hours=payload.budget_hours,
        billing_type=payload.billing_type,
        fixed_price_amount=payload.fixed_price_amount,
        budget_amount_nok=payload.budget_amount_nok,
        parent_project_id=payload.parent_project_id,
        progress_percent=payload.progress_percent,
        active=payload.active,
    )
    return _project_response(overview)


@router.get(
    "/companies/{company_id}/timer/prosjekter/lonnsomhet.csv",
    summary="Export project profitability report (CSV)",
    openapi_extra=KEY_READ,
)
async def export_prosjekt_lonnsomhet_csv(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> Response:
    """Download the company's project profitability report (prosjektregnskap) as Norwegian CSV.

    Exports every project (or only active projects with ``active_only=true``,
    optionally filtered to one financial year with ``aar=YYYY``)
    as UTF-8 with BOM, semicolon (``;``) delimiters, and comma decimals ready
    for Norwegian Microsoft Excel. Columns cover billing type, fixed price,
    progress %, hours, issued revenue, draft invoices, unbilled WIP (opptjent
    ikke fakturert), internal labor cost, direct expenses (rebill outlays plus
    posted GL expenses on the linked dimension), gross margin
    (dekningsbidrag), gross margin % (dekningsgrad), and NOK cost budget
    remaining. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await prosjekt_service.list_projects_profitability(
        db, company=context.company, active_only=active_only, year=aar
    )
    content = prosjekt_service.render_project_profitability_csv(context.company, rows)
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename="prosjektlonnsomhet.csv",
        fallback="prosjektlonnsomhet.csv",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/companies/{company_id}/timer/prosjekter/{project_id}/oversikt",
    openapi_extra=KEY_READ,
)
async def get_prosjekt_oversikt(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectResponse:
    """Return one project with its derived hours, budget remaining, and unbilled totals.

    Refusals: 404 ``project_not_found`` when the project id does not belong to
    this company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    overview = await timer_service.get_project_overview(
        db, company=context.company, project_id=project_id
    )
    return _project_response(overview)


@router.get(
    "/companies/{company_id}/timer/prosjekter/{project_id}/lonnsomhet",
    summary="Get project profitability and WIP",
    openapi_extra=KEY_READ,
)
async def get_prosjekt_lonnsomhet(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
    include_subprojects: Annotated[bool, Query()] = False,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> ProjectProfitabilityResponse:
    """Compute live project profitability (prosjektregnskap), WIP, GL P&L by account, and margin.

    Combines exact ``Decimal`` revenue and costs:
    - ``billed_revenue_nok``: net NOK sum of issued sales invoices linked via
      billed time entries, rebill outlays, fixed-price ``a-konto`` milestones,
      or direct ``SalesDocument.project_id`` (minus issued credit notes).
    - ``gl_dimension_revenue_nok``: additional posted GL income (``AccountType.INNTEKT``,
      such as grants/tilskudd or cash sales) tagged with the project's
      ``PROSJEKT`` dimension value, excluding vouchers already counted in
      ``billed_revenue_nok``.
    - ``unbilled_wip_nok`` (opptjent ikke fakturert): for ``timepris``,
      unbilled billable hours plus unbilled rebill outlays with markup; for
      ``fastpris``, ``fixed_price_amount * progress_percent / 100 -
      billed_revenue_nok`` plus any unbilled outlays (negative when billed
      ahead of progress / forskuddsfakturert).
    - ``internal_labor_cost_nok``: all logged hours valued at each employee's
      ``internal_cost_rate`` from ``employee_time_settings``.
    - ``direct_expenses_nok``: rebill outlay cost amounts plus posted GL
      expense lines (``AccountType.KOSTNAD``) tagged with the project's
      ``dimension_value_id`` (including supplier invoices, Innboks receipts,
      and posted travel/drive claims, excluding vouchers already linked as
      rebill outlays so costs are never double-counted).
    - ``accounts``: per-NS 4102 account P&L breakdown (``gl_revenue_total_nok``,
      ``gl_cost_total_nok``, ``gl_result_nok``) plus ``available_years``.
    - ``gross_margin_nok`` (dekningsbidrag), ``gross_margin_percent``
      (dekningsgrad %), and ``budget_nok_remaining`` (cost budget minus total
      cost).

    Pass ``include_subprojects=true`` to consolidate child projects under
    ``project_id``, and optional ``aar=YYYY`` to filter to one financial year.
    Refusals: 404 ``project_not_found``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    prof = await prosjekt_service.project_profitability(
        db,
        company=context.company,
        project_id=project_id,
        include_subprojects=include_subprojects,
        year=aar,
    )
    return _profitability_response(prof)


@router.patch(
    "/companies/{company_id}/timer/prosjekter/{project_id}",
    openapi_extra=key_write("endre et prosjekt for timeregistrering"),
)
async def update_prosjekt(
    project_id: int,
    payload: UpdateProjectRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectResponse:
    """Update a project's metadata, billing type, fixed price, budgets, progress, or active flag.

    Only fields present in the JSON body are updated. Changing
    ``default_hourly_rate`` applies to future time entries only and never alters
    already logged hours or issued invoices.

    Refusals: 404 ``project_not_found``, ``party_not_found``, or
    ``dimension_not_found``; 409 ``duplicate_project_code``; 422
    ``invalid_timer_data`` (including circular ``parent_project_id``). Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    overview = await timer_service.update_project(
        db,
        company=context.company,
        project_id=project_id,
        code=payload.code if "code" in fields and payload.code is not None else timer_service.UNSET,
        name=payload.name if "name" in fields and payload.name is not None else timer_service.UNSET,
        party_id=payload.party_id if "party_id" in fields else timer_service.UNSET,
        dimension_value_id=payload.dimension_value_id
        if "dimension_value_id" in fields
        else timer_service.UNSET,
        default_hourly_rate=payload.default_hourly_rate
        if "default_hourly_rate" in fields and payload.default_hourly_rate is not None
        else timer_service.UNSET,
        default_tax_code=payload.default_tax_code
        if "default_tax_code" in fields and payload.default_tax_code is not None
        else timer_service.UNSET,
        budget_hours=payload.budget_hours if "budget_hours" in fields else timer_service.UNSET,
        billing_type=payload.billing_type
        if "billing_type" in fields and payload.billing_type is not None
        else timer_service.UNSET,
        fixed_price_amount=payload.fixed_price_amount
        if "fixed_price_amount" in fields
        else timer_service.UNSET,
        budget_amount_nok=payload.budget_amount_nok
        if "budget_amount_nok" in fields
        else timer_service.UNSET,
        parent_project_id=payload.parent_project_id
        if "parent_project_id" in fields
        else timer_service.UNSET,
        progress_percent=payload.progress_percent
        if "progress_percent" in fields and payload.progress_percent is not None
        else timer_service.UNSET,
        active=payload.active
        if "active" in fields and payload.active is not None
        else timer_service.UNSET,
    )
    return _project_response(overview)


@router.delete(
    "/companies/{company_id}/timer/prosjekter/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et prosjekt uten registreringer"),
)
async def delete_prosjekt(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a project that has no recorded hours, outlays, milestones, clocks, or sub-projects.

    Refuses with 409 ``project_in_use`` once any time entry, rebill outlay,
    a-konto milestone, active clock, or child project references this project;
    deactivate the project via ``PATCH`` with ``{"active": false}`` instead to
    keep history intact.

    Refusals: 404 ``project_not_found``; 409 ``project_in_use``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await timer_service.delete_project(db, company=context.company, project_id=project_id)


# --- 1-click Bill to Draft Invoice & Fixed-Price A-konto -----------------------------


@router.post(
    "/companies/{company_id}/timer/prosjekter/{project_id}/fakturer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast fra timer og utlegg"),
)
async def fakturer_prosjekt(
    project_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: InvoiceProjectRequest | None = None,
) -> InvoiceProjectResponse:
    """Create a draft sales invoice (fakturautkast) from unbilled project hours and outlays.

    Gathers either the selected ``entry_ids`` / ``expense_ids``, or all unbilled
    billable time entries (optionally filtered to ``worked_on`` inside
    ``[date_from, date_to]``) and unbilled rebill outlays on ``project_id``
    (mutually exclusive with ``entry_ids``; ``date_from``/``date_to`` filter
    time entries while ``include_expenses``/``expense_ids`` control outlays).
    Builds invoice lines from exact ``duration_seconds`` (grouped by activity
    and hourly rate when ``group_by="aktivitet"``, or one line per entry when
    ``group_by="linje"``, with up to 6-decimal ``HUR`` quantities so
    non-terminating durations like ``1:20`` bill to the exact øre),
    creates a normal ``utkast`` invoice for the project's customer, copies any
    EHF-compatible receipt attachments from linked outlay vouchers when
    ``include_outlay_attachments=true``, and stamps every included entry and
    outlay atomically with ``invoiced_document_id`` so nothing can be
    double-billed.

    Pass ``currency_code`` (e.g. ``"GBP"``, ``"EUR"``, ``"USD"``) and optional
    ``exchange_rate`` (omitted auto-fetches Norges Bank's latest midkurs) plus
    optional ``language`` (``"nb"`` or ``"en"``) to convert NOK hourly rates and
    rebill outlays into a foreign-currency draft invoice directly.

    Nothing is issued or sent automatically: review and issue the draft on
    ``/faktura/`` (or via the invoicing API). Discarding the draft frees the
    linked hours and outlays again.

    Refusals: 404 ``project_not_found``, ``time_entry_not_found``,
    ``rebill_expense_not_found``, or ``party_not_found``; 409
    ``nothing_to_invoice``, ``entry_already_invoiced``, or
    ``expense_already_invoiced``; 422 ``project_customer_required``,
    ``unsupported_currency``, ``invalid_exchange_rate``, or
    ``invalid_timer_data``; 502 ``exchange_rate_unavailable``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or InvoiceProjectRequest()
    billed = await timer_service.bill_project_to_draft(
        db,
        company=context.company,
        project_id=project_id,
        group_by=body.group_by,
        entry_ids=body.entry_ids,
        expense_ids=body.expense_ids,
        date_from=body.date_from,
        date_to=body.date_to,
        include_expenses=body.include_expenses,
        party_id=body.party_id,
        delivery_date=body.delivery_date,
        due_date=body.due_date,
        currency_code=body.currency_code,
        exchange_rate=body.exchange_rate,
        language=body.language,
        note=body.note,
        storage=storage,
        include_outlay_attachments=body.include_outlay_attachments,
        uploaded_by_user_id=user.id,
    )
    return InvoiceProjectResponse(
        company_id=billed.company_id,
        document_id=billed.document_id,
        status=billed.status,
        buyer_name=billed.buyer_name,
        project_id=billed.project_id,
        project_code=billed.project_code,
        project_name=billed.project_name,
        billed_entry_count=billed.billed_entry_count,
        billed_hours=billed.billed_hours,
        billed_duration_seconds=billed.billed_duration_seconds,
        billed_duration_display=format_duration(billed.billed_duration_seconds),
        billed_expense_count=billed.billed_expense_count,
        net_total=billed.net_total,
        vat_total=billed.vat_total,
        gross_total=billed.gross_total,
        line_count=billed.line_count,
        attached_receipt_count=billed.attached_receipt_count,
        currency_code=billed.currency_code,
        exchange_rate=billed.exchange_rate,
    )


@router.post(
    "/companies/{company_id}/timer/prosjekter/{project_id}/akonto-faktura",
    status_code=status.HTTP_201_CREATED,
    summary="Create draft a-konto milestone invoice",
    openapi_extra=key_write("opprette utkast til a-konto faktura for fastprisprosjekt"),
)
async def fakturer_prosjekt_akonto(
    project_id: int,
    payload: BillMilestoneRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> BillMilestoneResponse:
    """Create a draft ``a-konto`` milestone sales invoice for a fixed-price project.

    Pass either ``percent`` (percentage of ``fixed_price_amount``) or an
    explicit net NOK ``amount_nok`` ex VAT (mutually exclusive). Myntos checks
    existing draft and issued milestone invoices on the project (net of issued
    credit notes) and refuses with 422 ``milestone_exceeds_contract`` if the
    new milestone would exceed the remaining contract value, unless
    ``allow_exceed_contract=true`` is passed explicitly.

    Creates a normal ``utkast`` invoice in ``/faktura/`` without issuing or
    sending anything; deleting an unissued draft releases the milestone
    contract value automatically. Set ``update_progress=true`` to advance
    ``progress_percent`` to match cumulative billed contract share.

    Refusals: 404 ``project_not_found`` or ``party_not_found``; 422
    ``project_customer_required``, ``milestone_exceeds_contract``, or
    ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await prosjekt_service.bill_fixed_price_milestone(
        db,
        company=context.company,
        user=user,
        project_id=project_id,
        percent=payload.percent,
        amount_nok=payload.amount_nok,
        description=payload.description,
        party_id=payload.party_id,
        delivery_date=payload.delivery_date,
        due_date=payload.due_date,
        note=payload.note,
        update_progress=payload.update_progress,
        allow_exceed_contract=payload.allow_exceed_contract,
    )
    return BillMilestoneResponse(
        company_id=result.company_id,
        project_id=result.project_id,
        project_code=result.project_code,
        project_name=result.project_name,
        milestone_id=result.milestone_id,
        document_id=result.document_id,
        status=result.status,
        buyer_name=result.buyer_name,
        description=result.description,
        percent_billed=result.percent_billed,
        net_total=result.net_total,
        vat_total=result.vat_total,
        gross_total=result.gross_total,
        remaining_contract_value_nok=result.remaining_contract_value_nok,
        progress_percent=result.progress_percent,
    )


# --- Project Member Access -----------------------------------------------------------


@router.get(
    "/companies/{company_id}/timer/prosjekter/{project_id}/medlemmer",
    summary="List project member access restrictions (human-only)",
)
async def get_prosjekt_medlemmer(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectAccessResponse:
    """Read whether ``project_id`` restricts time logging to specific company members.

    When ``restrict_members`` is false (default), every active member and
    ``ansatt`` user in the company can log hours on the project. When true,
    only users in ``members`` (plus admins and owners) see the project on
    ``timelister.myntos.no``. Requires ``ledger:close`` (manager-only).
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    view = await timer_self_service.get_project_access(
        db, company=context.company, project_id=project_id
    )
    return ProjectAccessResponse(
        company_id=view.company_id,
        project_id=view.project_id,
        project_code=view.project_code,
        project_name=view.project_name,
        restrict_members=view.restrict_members,
        members=[
            ProjectMemberResponse(
                user_id=m.user_id,
                full_name=m.full_name,
                email=m.email,
                role=m.role,
            )
            for m in view.members
        ],
    )


@router.put(
    "/companies/{company_id}/timer/prosjekter/{project_id}/medlemmer",
    summary="Update project member access restrictions (human-only)",
)
async def set_prosjekt_medlemmer(
    project_id: int,
    payload: SetProjectAccessRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectAccessResponse:
    """Configure which company members may see and log hours on ``project_id``.

    Every supplied ``user_id`` must hold a membership in this company (422
    ``invalid_timer_data`` otherwise). Refusals: 404 ``project_not_found``;
    422 ``invalid_timer_data``. Requires ``ledger:close`` (manager-only).
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    view = await timer_self_service.set_project_access(
        db,
        company=context.company,
        project_id=project_id,
        restrict_members=payload.restrict_members,
        user_ids=payload.user_ids,
    )
    return ProjectAccessResponse(
        company_id=view.company_id,
        project_id=view.project_id,
        project_code=view.project_code,
        project_name=view.project_name,
        restrict_members=view.restrict_members,
        members=[
            ProjectMemberResponse(
                user_id=m.user_id,
                full_name=m.full_name,
                email=m.email,
                role=m.role,
            )
            for m in view.members
        ],
    )
