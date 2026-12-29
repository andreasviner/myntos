"""Contract vault, property/lease register, and control/HMS checklist API.

Covers:
- Company contracts (avtalearkiv) with notice-period renewal alerts.
- Property & commercial leases with Norwegian KPI (CPI) rent indexation
  (husleieloven § 4-2) and one-click monthly rent draft invoicing (supporting
  both exempt leases and voluntarily VAT-registered commercial leases at 25 %).
- Control, quality, and HMS checklists (internkontrollforskriften § 5) with a
  Norwegian starter HMS template and formal sign-off.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.v1.avtaler_schemas import (
    ChecklistItemResponse as ChecklistItemResponse,
)
from myntos.api.v1.avtaler_schemas import (
    ChecklistResponse as ChecklistResponse,
)
from myntos.api.v1.avtaler_schemas import (
    ContractAlertResponse as ContractAlertResponse,
)
from myntos.api.v1.avtaler_schemas import (
    ContractResponse as ContractResponse,
)
from myntos.api.v1.avtaler_schemas import (
    CpiAdjustmentRequest as CpiAdjustmentRequest,
)
from myntos.api.v1.avtaler_schemas import (
    CpiAdjustmentResponse as CpiAdjustmentResponse,
)
from myntos.api.v1.avtaler_schemas import (
    CreateChecklistRequest as CreateChecklistRequest,
)
from myntos.api.v1.avtaler_schemas import (
    CreateContractRequest as CreateContractRequest,
)
from myntos.api.v1.avtaler_schemas import (
    CreateHmsStarterRequest as CreateHmsStarterRequest,
)
from myntos.api.v1.avtaler_schemas import (
    CreateLeaseRequest as CreateLeaseRequest,
)
from myntos.api.v1.avtaler_schemas import (
    GenerateRentInvoicesRequest as GenerateRentInvoicesRequest,
)
from myntos.api.v1.avtaler_schemas import (
    GenerateRentInvoicesResponse as GenerateRentInvoicesResponse,
)
from myntos.api.v1.avtaler_schemas import (
    LeaseResponse as LeaseResponse,
)
from myntos.api.v1.avtaler_schemas import (
    RentInvoiceItemResponse as RentInvoiceItemResponse,
)
from myntos.api.v1.avtaler_schemas import (
    SignChecklistRequest as SignChecklistRequest,
)
from myntos.api.v1.avtaler_schemas import (
    UpdateChecklistItemRequest as UpdateChecklistItemRequest,
)
from myntos.api.v1.avtaler_schemas import (
    UpdateContractRequest as UpdateContractRequest,
)
from myntos.api.v1.avtaler_schemas import (
    UpdateLeaseRequest as UpdateLeaseRequest,
)
from myntos.domain.avtaler import service
from myntos.domain.avtaler.models import CompanyContract, ControlChecklist
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError

router = APIRouter(prefix="/companies/{company_id}/avtaler", tags=["avtaler"])


# --- Serializers ------------------------------------------------------------------------


def _contract_resp(c: CompanyContract) -> ContractResponse:
    return ContractResponse(
        id=c.id,
        company_id=c.company_id,
        title=c.title,
        counterparty_name=c.counterparty_name,
        party_id=c.party_id,
        contract_kind=c.contract_kind,
        start_date=c.start_date,
        end_date=c.end_date,
        notice_days=c.notice_days,
        auto_renews=c.auto_renews,
        annual_value_nok=c.annual_value_nok,
        status=c.status,
        notes=c.notes,
        created_at=c.created_at,
    )


def _lease_resp(v: service.LeaseView) -> LeaseResponse:
    ls = v.lease
    return LeaseResponse(
        id=ls.id,
        company_id=ls.company_id,
        property_name=ls.property_name,
        unit_label=ls.unit_label,
        tenant_party_id=ls.tenant_party_id,
        tenant_name=v.tenant_name,
        tenant_orgnr=v.tenant_orgnr,
        start_date=ls.start_date,
        end_date=ls.end_date,
        monthly_rent_nok=ls.monthly_rent_nok,
        monthly_shared_cost_nok=ls.monthly_shared_cost_nok,
        vat_applicable=ls.vat_applicable,
        deposit_amount_nok=ls.deposit_amount_nok,
        deposit_account=ls.deposit_account,
        cpi_base_index=ls.cpi_base_index,
        last_adjusted_on=ls.last_adjusted_on,
        active=ls.active,
        created_at=ls.created_at,
    )


def _checklist_resp(c: ControlChecklist) -> ChecklistResponse:
    return ChecklistResponse(
        id=c.id,
        company_id=c.company_id,
        checklist_kind=c.checklist_kind,
        title=c.title,
        project_id=c.project_id,
        status=c.status,
        signed_by_name=c.signed_by_name,
        signed_at=c.signed_at,
        created_at=c.created_at,
        items=[
            ChecklistItemResponse(
                id=i.id,
                checklist_id=i.checklist_id,
                prompt=i.prompt,
                result=i.result,
                comment=i.comment,
                sort_order=i.sort_order,
            )
            for i in c.items
        ],
    )


# --- Routes: Contracts ------------------------------------------------------------------


@router.get(
    "/kontrakter",
    response_model=list[ContractResponse],
    summary="List contracts in the company contract vault",
    openapi_extra=KEY_READ,
)
async def list_company_contracts(
    context: CurrentCompany,
    db: DbSession,
    kind: Annotated[str | None, Query()] = None,
    contract_status: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ContractResponse]:
    """List contracts registered in the company vault (`avtalearkiv`), ordered by upcoming
    renewal or end date. Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_contracts(
        db,
        company=context.company,
        contract_kind=kind,
        status=contract_status,
        limit=limit,
        offset=offset,
    )
    return [_contract_resp(r) for r in rows]


@router.get(
    "/kontrakter/varsler",
    response_model=list[ContractAlertResponse],
    summary="List upcoming contract notice and renewal alerts",
    openapi_extra=KEY_READ,
)
async def list_contract_alerts(
    context: CurrentCompany,
    db: DbSession,
    dager: Annotated[int, Query(ge=1, le=365)] = 90,
) -> list[ContractAlertResponse]:
    """List active contracts whose notice deadline (``end_date - notice_days``) is near."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    alerts = await service.list_renewal_alerts(db, company=context.company, within_days=dager)
    return [
        ContractAlertResponse(
            contract_id=a.contract.id,
            title=a.contract.title,
            counterparty_name=a.contract.counterparty_name,
            contract_kind=a.contract.contract_kind,
            end_date=a.contract.end_date or a.notice_deadline,
            notice_days=a.contract.notice_days,
            notice_deadline=a.notice_deadline,
            days_until_notice=a.days_until_notice,
            days_until_end=a.days_until_end,
            auto_renews=a.contract.auto_renews,
            severity=a.severity,
        )
        for a in alerts
    ]


@router.post(
    "/kontrakter",
    response_model=ContractResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new contract in the vault",
    openapi_extra=key_write("registrere en avtale"),
)
async def create_company_contract(
    payload: CreateContractRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ContractResponse:
    """Store a supplier, customer, lease, insurance, license, or financing contract (`avtale`)
    in the company vault.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_contract(
        db,
        company=context.company,
        user_id=user.id,
        title=payload.title,
        counterparty_name=payload.counterparty_name,
        party_id=payload.party_id,
        contract_kind=payload.contract_kind,
        start_date=payload.start_date,
        end_date=payload.end_date,
        notice_days=payload.notice_days,
        auto_renews=payload.auto_renews,
        annual_value_nok=payload.annual_value_nok,
        status=payload.status,
        notes=payload.notes,
    )
    await db.commit()
    return _contract_resp(row)


@router.patch(
    "/kontrakter/{contract_id}",
    response_model=ContractResponse,
    summary="Update a stored contract",
    openapi_extra=key_write("oppdatere en avtale"),
)
async def update_company_contract(
    contract_id: int,
    payload: UpdateContractRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ContractResponse:
    """Update a stored contract's status, end date, notice period, annual value, auto-renewal, or
    notes.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_contract(
        db,
        company=context.company,
        contract_id=contract_id,
        title=payload.title,
        counterparty_name=payload.counterparty_name,
        contract_kind=payload.contract_kind,
        end_date=payload.end_date,
        clear_end_date=payload.clear_end_date,
        notice_days=payload.notice_days,
        auto_renews=payload.auto_renews,
        annual_value_nok=payload.annual_value_nok,
        status=payload.status,
        notes=payload.notes,
    )
    await db.commit()
    return _contract_resp(row)


@router.delete(
    "/kontrakter/{contract_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a contract from the vault",
    openapi_extra=key_write("slette en avtale"),
)
async def delete_company_contract(
    contract_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Remove a contract record (`avtale`) from the company contract vault strictly within
    ``company_id``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_contract(db, company=context.company, contract_id=contract_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Routes: Property Leases ------------------------------------------------------------


@router.get(
    "/utleie",
    response_model=list[LeaseResponse],
    summary="List property leases",
    openapi_extra=KEY_READ,
)
async def list_property_leases(
    context: CurrentCompany,
    db: DbSession,
    kun_aktive: Annotated[bool, Query()] = False,
) -> list[LeaseResponse]:
    """List property and commercial unit rental leases (`leieforhold`) registered for this landlord
    company.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    views = await service.list_leases(db, company=context.company, active_only=kun_aktive)
    return [_lease_resp(v) for v in views]


@router.post(
    "/utleie",
    response_model=LeaseResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a property lease",
    openapi_extra=key_write("opprette et leieforhold"),
)
async def create_property_lease(
    payload: CreateLeaseRequest,
    context: CurrentCompany,
    db: DbSession,
) -> LeaseResponse:
    """Register a property rental lease linked to a customer (tenant) party.

    Set ``vat_applicable=true`` for voluntarily VAT-registered commercial leases
    (merverdiavgiftsloven § 2-3, 25 % output VAT).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and (payload.deposit_account or "").strip():
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke sette depositumskonto på leieforhold. Personen må legge inn "
            "kontonummer selv i Myntos."
        )
    view = await service.create_lease(
        db,
        company=context.company,
        property_name=payload.property_name,
        unit_label=payload.unit_label,
        tenant_party_id=payload.tenant_party_id,
        start_date=payload.start_date,
        end_date=payload.end_date,
        monthly_rent_nok=payload.monthly_rent_nok,
        monthly_shared_cost_nok=payload.monthly_shared_cost_nok,
        vat_applicable=payload.vat_applicable,
        deposit_amount_nok=payload.deposit_amount_nok,
        deposit_account=payload.deposit_account,
        cpi_base_index=payload.cpi_base_index,
        active=payload.active,
    )
    await db.commit()
    return _lease_resp(view)


@router.patch(
    "/utleie/{lease_id}",
    response_model=LeaseResponse,
    summary="Update a property lease",
    openapi_extra=key_write("oppdatere et leieforhold"),
)
async def update_property_lease(
    lease_id: int,
    payload: UpdateLeaseRequest,
    context: CurrentCompany,
    db: DbSession,
) -> LeaseResponse:
    """Update rent, shared costs, VAT registration flag, deposit, CPI index, or active flag."""
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and "deposit_account" in payload.model_fields_set:
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke endre depositumskonto på leieforhold. Personen må endre "
            "kontonummer selv i Myntos."
        )
    view = await service.update_lease(
        db,
        company=context.company,
        lease_id=lease_id,
        property_name=payload.property_name,
        unit_label=payload.unit_label,
        end_date=payload.end_date,
        monthly_rent_nok=payload.monthly_rent_nok,
        monthly_shared_cost_nok=payload.monthly_shared_cost_nok,
        vat_applicable=payload.vat_applicable,
        deposit_amount_nok=payload.deposit_amount_nok,
        deposit_account=payload.deposit_account,
        cpi_base_index=payload.cpi_base_index,
        active=payload.active,
    )
    await db.commit()
    return _lease_resp(view)


@router.delete(
    "/utleie/{lease_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a property lease",
    openapi_extra=key_write("slette et leieforhold"),
)
async def delete_property_lease(
    lease_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Remove a property rental lease (`leieforhold`) from the landlord register without altering
    issued invoices.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_lease(db, company=context.company, lease_id=lease_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/utleie/{lease_id}/kpi-justering",
    response_model=CpiAdjustmentResponse,
    summary="Calculate or apply KPI/CPI rent indexation (husleieloven § 4-2)",
    openapi_extra=key_write("kpi-justere husleie"),
)
async def kpi_adjust_property_lease(
    lease_id: int,
    payload: CpiAdjustmentRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CpiAdjustmentResponse:
    """Preview (``bruk=false``) or apply (``bruk=true``) SSB KPI rent indexation.

    When applied, updates ``monthly_rent_nok``, ``cpi_base_index``, and
    ``last_adjusted_on`` on the lease record.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    res = await service.adjust_lease_cpi(
        db,
        company=context.company,
        lease_id=lease_id,
        new_cpi_index=payload.new_cpi_index,
        adjustment_date=payload.adjustment_date,
        share_percent=payload.share_percent,
        apply=payload.bruk,
    )
    if payload.bruk:
        await db.commit()
    return CpiAdjustmentResponse(
        company_id=context.company.id,
        lease_id=res.lease_id,
        old_monthly_rent_nok=res.old_monthly_rent_nok,
        new_monthly_rent_nok=res.new_monthly_rent_nok,
        change_nok=res.change_nok,
        change_percent=res.change_percent,
        old_cpi_index=res.old_cpi_index,
        new_cpi_index=res.new_cpi_index,
        share_percent=res.share_percent,
        adjustment_date=res.adjustment_date,
        applied=res.applied,
    )


@router.post(
    "/utleie/fakturer",
    response_model=GenerateRentInvoicesResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate monthly rent draft invoices for active leases",
    openapi_extra=key_write("opprette husleiefakturaer som utkast"),
)
async def generate_rent_draft_invoices(
    payload: GenerateRentInvoicesRequest,
    context: CurrentCompany,
    db: DbSession,
) -> GenerateRentInvoicesResponse:
    """Create draft sales invoices for one or all active leases for ``(year, month)``.

    Uses VAT code ``3`` (25 %) when ``vat_applicable`` is true (voluntarily
    registered commercial lease), ``6`` (exempt) when the landlord is VAT-registered
    but the lease is exempt, or ``0`` when the landlord is not VAT-registered.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    res = await service.generate_monthly_rent_invoices(
        db,
        company=context.company,
        year=payload.year,
        month=payload.month,
        due_date=payload.due_date,
        lease_ids=payload.lease_ids,
    )
    await db.commit()
    return GenerateRentInvoicesResponse(
        company_id=context.company.id,
        year=res.year,
        month=res.month,
        created_count=res.created_count,
        total_net_nok=res.total_net_nok,
        items=[
            RentInvoiceItemResponse(
                lease_id=it.lease_id,
                property_name=it.property_name,
                unit_label=it.unit_label,
                tenant_party_id=it.tenant_party_id,
                tenant_name=it.tenant_name,
                document_id=it.document_id,
                tax_code=it.tax_code,
                net_amount_nok=it.net_amount_nok,
            )
            for it in res.items
        ],
    )


# --- Routes: Control & HMS Checklists ---------------------------------------------------


@router.get(
    "/sjekklister",
    response_model=list[ChecklistResponse],
    summary="List control and HMS checklists",
    openapi_extra=KEY_READ,
)
async def list_control_checklists(
    context: CurrentCompany,
    db: DbSession,
    kind: Annotated[str | None, Query()] = None,
    project_id: Annotated[int | None, Query()] = None,
) -> list[ChecklistResponse]:
    """List HMS, quality, inspection, and deviation checklists (`kontrollskjema`) with all
    checkpoint items.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_checklists(
        db, company=context.company, checklist_kind=kind, project_id=project_id
    )
    return [_checklist_resp(r) for r in rows]


@router.post(
    "/sjekklister",
    response_model=ChecklistResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a control or HMS checklist",
    openapi_extra=key_write("opprette et kontrollskjema"),
)
async def create_control_checklist(
    payload: CreateChecklistRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ChecklistResponse:
    """Create a new control, quality, HMS, or deviation checklist (`kontrollskjema`) with ordered
    checkpoints.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_checklist(
        db,
        company=context.company,
        user_id=user.id,
        title=payload.title,
        checklist_kind=payload.checklist_kind,
        project_id=payload.project_id,
        prompts=payload.prompts,
    )
    await db.commit()
    return _checklist_resp(row)


@router.post(
    "/sjekklister/hms-mal",
    response_model=ChecklistResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a Norwegian HMS starter checklist (internkontrollforskriften § 5)",
    openapi_extra=key_write("opprette standard HMS-sjekkliste"),
)
async def create_hms_starter_checklist(
    payload: CreateHmsStarterRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ChecklistResponse:
    """Create a pre-populated Norwegian HMS vernerunde / internkontroll checklist under
    internkontrollforskriften § 5.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_hms_starter_checklist(
        db,
        company=context.company,
        user_id=user.id,
        title=payload.title,
        project_id=payload.project_id,
    )
    await db.commit()
    return _checklist_resp(row)


@router.patch(
    "/sjekklister/{checklist_id}/punkter/{item_id}",
    response_model=ChecklistItemResponse,
    summary="Update a checklist item's result and comment",
    openapi_extra=key_write("oppdatere et sjekklistepunkt"),
)
async def update_control_checklist_item(
    checklist_id: int,
    item_id: int,
    payload: UpdateChecklistItemRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ChecklistItemResponse:
    """Set a checkpoint to ``ok``, ``avvik``, ``ikke_relevant``, or ``venter`` with notes."""
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    item = await service.update_checklist_item(
        db,
        company=context.company,
        checklist_id=checklist_id,
        item_id=item_id,
        result=payload.result,
        comment=payload.comment,
    )
    await db.commit()
    return ChecklistItemResponse(
        id=item.id,
        checklist_id=item.checklist_id,
        prompt=item.prompt,
        result=item.result,
        comment=item.comment,
        sort_order=item.sort_order,
    )


@router.post(
    "/sjekklister/{checklist_id}/signere",
    response_model=ChecklistResponse,
    summary="Sign off a completed control or HMS checklist",
    openapi_extra=key_write("signere et kontrollskjema"),
)
async def sign_control_checklist(
    checklist_id: int,
    payload: SignChecklistRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ChecklistResponse:
    """Record formal sign-off (`signert`) on a control or HMS checklist once all checkpoint
    items are evaluated.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.sign_checklist(
        db,
        company=context.company,
        checklist_id=checklist_id,
        signed_by_name=payload.signed_by_name,
        status=payload.status,
    )
    await db.commit()
    return _checklist_resp(row)


@router.delete(
    "/sjekklister/{checklist_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a control or HMS checklist",
    openapi_extra=key_write("slette et kontrollskjema"),
)
async def delete_control_checklist(
    checklist_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete a control or HMS checklist (`kontrollskjema`) and all of its checkpoint items within
    ``company_id``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_checklist(db, company=context.company, checklist_id=checklist_id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
