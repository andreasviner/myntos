"""HR & Personnel (HR og personal) endpoints.

Covers employee personnel files (personalmapper), post-July-2024 Norwegian
employment contracts (arbeidsavtaler iht. arbeidsmiljøloven § 14-6) with
pure-Python A4 PDF generation, onboarding & offboarding checklists (including
one-click Norwegian standard starter templates), course & safety certificate
expiry tracking, and company equipment handover registers.

Security & GDPR boundaries:
- Strictly company-scoped through ``CurrentCompany`` (404 across companies).
- Employee national IDs (``fnr``) are NEVER returned in plaintext (only
  ``fnr_masked``) and NEVER printed on employment contract PDFs.
- Signed contracts cannot be deleted (refused with 409 ``hr_contract_state``);
  mark them ``avsluttet`` upon termination.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.files import file_response
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.hr import service
from myntos.domain.hr.models import (
    HrCertificate,
    HrChecklistItem,
    HrContract,
    HrEmployeeProfile,
    HrEquipment,
)
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["hr"])


# --- Schemas ----------------------------------------------------------------------------


class HrOverviewResponse(BaseModel):
    company_id: int
    active_employees: int
    profiles_count: int
    contracts_count: int
    unsigned_contracts_count: int
    open_onboarding_tasks: int
    open_offboarding_tasks: int
    expiring_certificates_60d: int
    expired_certificates: int
    unreturned_equipment: int


class HrProfileResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    job_title: str | None
    department_name: str | None
    manager_name: str | None
    next_of_kin_name: str | None
    next_of_kin_phone: str | None
    next_of_kin_relation: str | None
    probation_end_date: date | None
    notice_period_months: int
    notes: str | None
    updated_at: datetime


class UpsertHrProfileRequest(BaseModel):
    job_title: str | None = Field(default=None, max_length=160)
    department_name: str | None = Field(default=None, max_length=120)
    manager_name: str | None = Field(default=None, max_length=160)
    next_of_kin_name: str | None = Field(default=None, max_length=160)
    next_of_kin_phone: str | None = Field(default=None, max_length=40)
    next_of_kin_relation: str | None = Field(default=None, max_length=80)
    probation_end_date: date | None = None
    notice_period_months: int = Field(default=3, ge=0, le=24)
    notes: str | None = Field(default=None, max_length=2000)


class HrContractResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    contract_type: str
    title: str
    start_date: date
    end_date: date | None
    workplace: str
    weekly_hours: Decimal
    monthly_salary: Decimal | None
    hourly_rate: Decimal | None
    probation_months: int
    notice_months: int
    tariff_agreement: str | None
    status: str
    signed_at: datetime | None
    created_at: datetime


class CreateHrContractRequest(BaseModel):
    employee_id: int
    contract_type: str = Field(default="fast", max_length=24)
    title: str = Field(min_length=1, max_length=160)
    start_date: date
    end_date: date | None = None
    workplace: str = Field(min_length=1, max_length=255)
    weekly_hours: Decimal = Decimal("37.50")
    monthly_salary: Decimal | None = None
    hourly_rate: Decimal | None = None
    probation_months: int = Field(default=6, ge=0, le=6)
    notice_months: int = Field(default=3, ge=0, le=24)
    tariff_agreement: str | None = Field(default=None, max_length=160)
    status: str = Field(default="utkast", max_length=16)


class UpdateHrContractRequest(BaseModel):
    contract_type: str | None = Field(default=None, max_length=24)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    start_date: date | None = None
    end_date: date | None = None
    clear_end_date: bool = False
    workplace: str | None = Field(default=None, min_length=1, max_length=255)
    weekly_hours: Decimal | None = None
    monthly_salary: Decimal | None = None
    hourly_rate: Decimal | None = None
    probation_months: int | None = Field(default=None, ge=0, le=6)
    notice_months: int | None = Field(default=None, ge=0, le=24)
    tariff_agreement: str | None = Field(default=None, max_length=160)
    status: str | None = Field(default=None, max_length=16)


class HrChecklistItemResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    phase: str
    title: str
    due_date: date | None
    completed: bool
    completed_at: datetime | None


class CreateHrChecklistItemRequest(BaseModel):
    employee_id: int
    phase: str = Field(max_length=16)
    title: str = Field(min_length=1, max_length=200)
    due_date: date | None = None


class ApplyChecklistTemplateRequest(BaseModel):
    employee_id: int
    phase: str = Field(max_length=16)
    reference_date: date | None = None


class UpdateHrChecklistItemRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    due_date: date | None = None
    clear_due_date: bool = False
    completed: bool | None = None


class HrCertificateResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    name: str
    issuer: str | None
    issued_date: date | None
    expires_at: date | None
    certificate_number: str | None
    notes: str | None
    created_at: datetime


class CreateHrCertificateRequest(BaseModel):
    employee_id: int
    name: str = Field(min_length=1, max_length=160)
    issuer: str | None = Field(default=None, max_length=160)
    issued_date: date | None = None
    expires_at: date | None = None
    certificate_number: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=500)


class UpdateHrCertificateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    issuer: str | None = Field(default=None, max_length=160)
    issued_date: date | None = None
    expires_at: date | None = None
    clear_expires_at: bool = False
    certificate_number: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=500)


class HrEquipmentResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    item_name: str
    serial_number: str | None
    handed_out_on: date
    returned_on: date | None
    value_nok: Decimal | None
    notes: str | None
    created_at: datetime


class CreateHrEquipmentRequest(BaseModel):
    employee_id: int
    item_name: str = Field(min_length=1, max_length=160)
    serial_number: str | None = Field(default=None, max_length=120)
    handed_out_on: date
    returned_on: date | None = None
    value_nok: Decimal | None = None
    notes: str | None = Field(default=None, max_length=500)


class UpdateHrEquipmentRequest(BaseModel):
    item_name: str | None = Field(default=None, min_length=1, max_length=160)
    serial_number: str | None = Field(default=None, max_length=120)
    handed_out_on: date | None = None
    returned_on: date | None = None
    clear_returned_on: bool = False
    value_nok: Decimal | None = None
    notes: str | None = Field(default=None, max_length=500)


# --- Serializers ------------------------------------------------------------------------


def _profile_response(row: HrEmployeeProfile) -> HrProfileResponse:
    return HrProfileResponse(
        id=row.id,
        company_id=row.company_id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        job_title=row.job_title,
        department_name=row.department_name,
        manager_name=row.manager_name,
        next_of_kin_name=row.next_of_kin_name,
        next_of_kin_phone=row.next_of_kin_phone,
        next_of_kin_relation=row.next_of_kin_relation,
        probation_end_date=row.probation_end_date,
        notice_period_months=row.notice_period_months,
        notes=row.notes,
        updated_at=row.updated_at,
    )


def _contract_response(row: HrContract) -> HrContractResponse:
    return HrContractResponse(
        id=row.id,
        company_id=row.company_id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        contract_type=row.contract_type,
        title=row.title,
        start_date=row.start_date,
        end_date=row.end_date,
        workplace=row.workplace,
        weekly_hours=row.weekly_hours,
        monthly_salary=row.monthly_salary,
        hourly_rate=row.hourly_rate,
        probation_months=row.probation_months,
        notice_months=row.notice_months,
        tariff_agreement=row.tariff_agreement,
        status=row.status,
        signed_at=row.signed_at,
        created_at=row.created_at,
    )


def _checklist_response(row: HrChecklistItem) -> HrChecklistItemResponse:
    return HrChecklistItemResponse(
        id=row.id,
        company_id=row.company_id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        phase=row.phase,
        title=row.title,
        due_date=row.due_date,
        completed=row.completed,
        completed_at=row.completed_at,
    )


def _certificate_response(row: HrCertificate) -> HrCertificateResponse:
    return HrCertificateResponse(
        id=row.id,
        company_id=row.company_id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        name=row.name,
        issuer=row.issuer,
        issued_date=row.issued_date,
        expires_at=row.expires_at,
        certificate_number=row.certificate_number,
        notes=row.notes,
        created_at=row.created_at,
    )


def _equipment_response(row: HrEquipment) -> HrEquipmentResponse:
    return HrEquipmentResponse(
        id=row.id,
        company_id=row.company_id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        item_name=row.item_name,
        serial_number=row.serial_number,
        handed_out_on=row.handed_out_on,
        returned_on=row.returned_on,
        value_nok=row.value_nok,
        notes=row.notes,
        created_at=row.created_at,
    )


# --- Routes: Overview -------------------------------------------------------------------


@router.get(
    "/companies/{company_id}/hr/oversikt",
    summary="Read HR & personnel dashboard overview",
    openapi_extra=KEY_READ,
)
async def get_hr_overview(context: CurrentCompany, db: DbSession) -> HrOverviewResponse:
    """Read company-wide HR summary counts (employees, unsigned contracts, tasks, expiry alerts).

    Counts active employees, filled personnel files, unsigned contracts
    (``utkast`` or ``sendt``), open onboarding/offboarding tasks, certificates
    already expired or expiring within 60 days, and unreturned company
    equipment. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    summary = await service.get_hr_overview(db, context.company)
    return HrOverviewResponse(
        company_id=context.company.id,
        active_employees=summary.active_employees,
        profiles_count=summary.profiles_count,
        contracts_count=summary.contracts_count,
        unsigned_contracts_count=summary.unsigned_contracts_count,
        open_onboarding_tasks=summary.open_onboarding_tasks,
        open_offboarding_tasks=summary.open_offboarding_tasks,
        expiring_certificates_60d=summary.expiring_certificates_60d,
        expired_certificates=summary.expired_certificates,
        unreturned_equipment=summary.unreturned_equipment,
    )


# --- Routes: Personnel Profiles ---------------------------------------------------------


@router.get(
    "/companies/{company_id}/hr/profiler",
    summary="List HR personnel files",
    openapi_extra=KEY_READ,
)
async def list_hr_profiles(context: CurrentCompany, db: DbSession) -> list[HrProfileResponse]:
    """List HR personnel files (personalmapper: job title, department, manager, next of kin).

    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_profiles(db, context.company)
    return [_profile_response(r) for r in rows]


@router.get(
    "/companies/{company_id}/hr/profiler/{employee_id}",
    summary="Read one employee's HR personnel file",
    openapi_extra=KEY_READ,
)
async def get_hr_profile(
    employee_id: int, context: CurrentCompany, db: DbSession
) -> HrProfileResponse:
    """Read one employee's HR personnel file (personalmappe).

    Refusals: 404 ``hr_profile_not_found`` when no profile has been saved for
    that employee in this company. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await service.get_profile(db, context.company, employee_id)
    return _profile_response(row)


@router.put(
    "/companies/{company_id}/hr/profiler/{employee_id}",
    summary="Create or update an employee's HR personnel file",
    openapi_extra=key_write("oppdatere personalmappe for en ansatt"),
)
async def upsert_hr_profile(
    employee_id: int,
    payload: UpsertHrProfileRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> HrProfileResponse:
    """Create or update an employee's HR personnel file (personalmappe).

    Stores job title, department, manager, emergency contact (pårørende),
    probation end date, notice period (0-24 months), and internal HR notes.
    Refusals: 404 ``employee_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.upsert_profile(
        db,
        company=context.company,
        employee_id=employee_id,
        user_id=user.id,
        job_title=payload.job_title,
        department_name=payload.department_name,
        manager_name=payload.manager_name,
        next_of_kin_name=payload.next_of_kin_name,
        next_of_kin_phone=payload.next_of_kin_phone,
        next_of_kin_relation=payload.next_of_kin_relation,
        probation_end_date=payload.probation_end_date,
        notice_period_months=payload.notice_period_months,
        notes=payload.notes,
    )
    return _profile_response(row)


# --- Routes: Employment Contracts (arbeidsavtaler, aml. § 14-6) -------------------------


@router.get(
    "/companies/{company_id}/hr/kontrakter",
    summary="List employment contracts (arbeidsavtaler)",
    openapi_extra=KEY_READ,
)
async def list_hr_contracts(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
) -> list[HrContractResponse]:
    """List Norwegian employment contracts (arbeidsavtaler), optionally filtered by employee.

    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_contracts(db, context.company, employee_id=employee_id)
    return [_contract_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/hr/kontrakter",
    status_code=status.HTTP_201_CREATED,
    summary="Create a Norwegian aml. § 14-6 employment contract",
    openapi_extra=key_write("opprette arbeidsavtale for en ansatt"),
)
async def create_hr_contract(
    payload: CreateHrContractRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> HrContractResponse:
    """Create a written Norwegian employment contract complying with post-July-2024 aml. § 14-6.

    Enforces statutory probation caps (max 6 months under aml. § 15-6, and max
    half the duration for fixed-term ``midlertidig`` contracts). Download the
    formatted A4 contract PDF via ``GET .../hr/kontrakter/{contract_id}/pdf``.
    Refusals: 404 ``employee_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_contract(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        user_id=user.id,
        contract_type=payload.contract_type,
        title=payload.title,
        start_date=payload.start_date,
        end_date=payload.end_date,
        workplace=payload.workplace,
        weekly_hours=payload.weekly_hours,
        monthly_salary=payload.monthly_salary,
        hourly_rate=payload.hourly_rate,
        probation_months=payload.probation_months,
        notice_months=payload.notice_months,
        tariff_agreement=payload.tariff_agreement,
        status=payload.status,
    )
    return _contract_response(row)


@router.patch(
    "/companies/{company_id}/hr/kontrakter/{contract_id}",
    summary="Update an employment contract or change status",
    openapi_extra=key_write("oppdatere arbeidsavtale for en ansatt"),
)
async def update_hr_contract(
    contract_id: int,
    payload: UpdateHrContractRequest,
    context: CurrentCompany,
    db: DbSession,
) -> HrContractResponse:
    """Update contract terms or status (``utkast`` -> ``sendt`` -> ``signert`` / ``avsluttet``).

    Setting ``status="signert"`` automatically stamps ``signed_at``. Refusals:
    404 ``hr_contract_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_contract(
        db,
        company=context.company,
        contract_id=contract_id,
        contract_type=payload.contract_type,
        title=payload.title,
        start_date=payload.start_date,
        end_date=payload.end_date,
        clear_end_date=payload.clear_end_date,
        workplace=payload.workplace,
        weekly_hours=payload.weekly_hours,
        monthly_salary=payload.monthly_salary,
        update_monthly_salary="monthly_salary" in payload.model_fields_set,
        hourly_rate=payload.hourly_rate,
        update_hourly_rate="hourly_rate" in payload.model_fields_set,
        probation_months=payload.probation_months,
        notice_months=payload.notice_months,
        tariff_agreement=payload.tariff_agreement,
        status=payload.status,
    )
    return _contract_response(row)


@router.delete(
    "/companies/{company_id}/hr/kontrakter/{contract_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an unsigned employment contract",
    openapi_extra=key_write("slette utkast til arbeidsavtale"),
)
async def delete_hr_contract(contract_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """Delete an unsigned employment contract draft (signed contracts are protected).

    Refusals: 404 ``hr_contract_not_found``; 409 ``hr_contract_state`` when the
    contract is already ``signert``. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_contract(db, company=context.company, contract_id=contract_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/companies/{company_id}/hr/kontrakter/{contract_id}/pdf",
    summary="Download Norwegian aml. § 14-6 employment contract PDF",
    openapi_extra=KEY_READ,
)
async def download_hr_contract_pdf(
    contract_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Generate and download a Norwegian arbeidsavtale A4 PDF (post-July-2024 aml. § 14-6).

    Includes every mandatory statutory clause (parties, workplace, duties,
    start/end date, probation, salary/payday, working hours/overtime, vacation/
    feriepenger, notice periods/aml. kap. 15, training, OTP pension provider &
    rate, tariff agreement, and signature block). Never prints employee ``fnr``.
    Refusals: 404 ``hr_contract_not_found``. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await service.render_contract_pdf(
        db, company=context.company, contract_id=contract_id
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="arbeidsavtale.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


# --- Routes: Onboarding & Offboarding Checklists ----------------------------------------


@router.get(
    "/companies/{company_id}/hr/sjekkliste",
    summary="List onboarding and offboarding checklist items",
    openapi_extra=KEY_READ,
)
async def list_hr_checklist(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    phase: Annotated[str | None, Query()] = None,
) -> list[HrChecklistItemResponse]:
    """List onboarding and offboarding checklist items, optionally filtered by employee or phase.

    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_checklist_items(
        db, context.company, employee_id=employee_id, phase=phase
    )
    return [_checklist_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/hr/sjekkliste/mal",
    status_code=status.HTTP_201_CREATED,
    summary="Apply standard Norwegian onboarding or offboarding checklist template",
    openapi_extra=key_write("opprette standard onboarding- eller offboarding-sjekkliste"),
)
async def apply_hr_checklist_template(
    payload: ApplyChecklistTemplateRequest,
    context: CurrentCompany,
    db: DbSession,
) -> list[HrChecklistItemResponse]:
    """Create standard Norwegian onboarding (8 items) or offboarding (7 items) starter checklist.

    Covers arbeidsavtale (§ 14-6), A-melding/skattekort, OTP & yrkesskadeforsikring,
    equipment handover/return, HMS introduction, probation review, final holiday-pay
    settlement, and written reference (attest, aml. § 15-15). Refusals: 404
    ``employee_not_found``; 422 ``invalid_hr_data``. Needs ``ledger:write``;
    keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    rows = await service.apply_checklist_template(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        phase=payload.phase,
        reference_date=payload.reference_date,
    )
    return [_checklist_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/hr/sjekkliste",
    status_code=status.HTTP_201_CREATED,
    summary="Add a custom onboarding or offboarding checklist item",
    openapi_extra=key_write("legge til punkt i HR-sjekkliste"),
)
async def create_hr_checklist_item(
    payload: CreateHrChecklistItemRequest,
    context: CurrentCompany,
    db: DbSession,
) -> HrChecklistItemResponse:
    """Add one custom onboarding or offboarding task for an employee.

    Refusals: 404 ``employee_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_checklist_item(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        phase=payload.phase,
        title=payload.title,
        due_date=payload.due_date,
    )
    return _checklist_response(row)


@router.patch(
    "/companies/{company_id}/hr/sjekkliste/{item_id}",
    summary="Update or toggle completion of a checklist item",
    openapi_extra=key_write("oppdatere punkt i HR-sjekkliste"),
)
async def update_hr_checklist_item(
    item_id: int,
    payload: UpdateHrChecklistItemRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> HrChecklistItemResponse:
    """Update title, due date, or toggle ``completed`` on an HR checklist item.

    Stamps ``completed_at`` and ``completed_by_user_id`` when marked complete.
    Refusals: 404 ``hr_checklist_item_not_found``; 422 ``invalid_hr_data``.
    Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_checklist_item(
        db,
        company=context.company,
        item_id=item_id,
        user_id=user.id,
        title=payload.title,
        due_date=payload.due_date,
        clear_due_date=payload.clear_due_date,
        completed=payload.completed,
    )
    return _checklist_response(row)


@router.delete(
    "/companies/{company_id}/hr/sjekkliste/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an HR checklist item",
    openapi_extra=key_write("slette punkt i HR-sjekkliste"),
)
async def delete_hr_checklist_item(
    item_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete one onboarding or offboarding checklist item.

    Refusals: 404 ``hr_checklist_item_not_found``. Needs ``ledger:write``; keys
    need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_checklist_item(db, company=context.company, item_id=item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Routes: Certificates & Courses -----------------------------------------------------


@router.get(
    "/companies/{company_id}/hr/sertifikater",
    summary="List employee certificates and courses",
    openapi_extra=KEY_READ,
)
async def list_hr_certificates(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    expiring_within_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
) -> list[HrCertificateResponse]:
    """List employee courses and certificates (HMS-kurs, Truckførerbevis, Førerkort CE, etc.).

    Pass ``expiring_within_days=60`` to filter to certificates that have already
    expired or expire within the next 60 days. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_certificates(
        db,
        context.company,
        employee_id=employee_id,
        expiring_within_days=expiring_within_days,
    )
    return [_certificate_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/hr/sertifikater",
    status_code=status.HTTP_201_CREATED,
    summary="Register an employee certificate or course",
    openapi_extra=key_write("registrere kurs eller sertifikat for en ansatt"),
)
async def create_hr_certificate(
    payload: CreateHrCertificateRequest,
    context: CurrentCompany,
    db: DbSession,
) -> HrCertificateResponse:
    """Register an employee certificate, license, or mandatory HMS course with expiry tracking.

    Refusals: 404 ``employee_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_certificate(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        name=payload.name,
        issuer=payload.issuer,
        issued_date=payload.issued_date,
        expires_at=payload.expires_at,
        certificate_number=payload.certificate_number,
        notes=payload.notes,
    )
    return _certificate_response(row)


@router.patch(
    "/companies/{company_id}/hr/sertifikater/{certificate_id}",
    summary="Update an employee certificate or course",
    openapi_extra=key_write("oppdatere kurs eller sertifikat for en ansatt"),
)
async def update_hr_certificate(
    certificate_id: int,
    payload: UpdateHrCertificateRequest,
    context: CurrentCompany,
    db: DbSession,
) -> HrCertificateResponse:
    """Update certificate details or renewal expiry date.

    Refusals: 404 ``hr_certificate_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_certificate(
        db,
        company=context.company,
        certificate_id=certificate_id,
        name=payload.name,
        issuer=payload.issuer,
        issued_date=payload.issued_date,
        expires_at=payload.expires_at,
        clear_expires_at=payload.clear_expires_at,
        certificate_number=payload.certificate_number,
        notes=payload.notes,
    )
    return _certificate_response(row)


@router.delete(
    "/companies/{company_id}/hr/sertifikater/{certificate_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an employee certificate or course",
    openapi_extra=key_write("slette kurs eller sertifikat for en ansatt"),
)
async def delete_hr_certificate(
    certificate_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete an employee certificate record.

    Refusals: 404 ``hr_certificate_not_found``. Needs ``ledger:write``; keys
    need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_certificate(db, company=context.company, certificate_id=certificate_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Routes: Equipment Register ---------------------------------------------------------


@router.get(
    "/companies/{company_id}/hr/utstyr",
    summary="List company equipment handed out to employees",
    openapi_extra=KEY_READ,
)
async def list_hr_equipment(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    unreturned_only: Annotated[bool, Query()] = False,
) -> list[HrEquipmentResponse]:
    """List company equipment handed out to employees (PC, phone, access card, keys).

    Pass ``unreturned_only=true`` to view items not yet returned. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_equipment(
        db,
        context.company,
        employee_id=employee_id,
        unreturned_only=unreturned_only,
    )
    return [_equipment_response(r) for r in rows]


@router.post(
    "/companies/{company_id}/hr/utstyr",
    status_code=status.HTTP_201_CREATED,
    summary="Register company equipment handed out to an employee",
    openapi_extra=key_write("registrere utlevert utstyr til en ansatt"),
)
async def create_hr_equipment(
    payload: CreateHrEquipmentRequest,
    context: CurrentCompany,
    db: DbSession,
) -> HrEquipmentResponse:
    """Register company equipment handed out to an employee with serial number and value.

    Refusals: 404 ``employee_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_equipment(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        item_name=payload.item_name,
        serial_number=payload.serial_number,
        handed_out_on=payload.handed_out_on,
        returned_on=payload.returned_on,
        value_nok=payload.value_nok,
        notes=payload.notes,
    )
    return _equipment_response(row)


@router.patch(
    "/companies/{company_id}/hr/utstyr/{equipment_id}",
    summary="Update equipment record or mark equipment returned",
    openapi_extra=key_write("oppdatere eller registrere innlevering av utstyr"),
)
async def update_hr_equipment(
    equipment_id: int,
    payload: UpdateHrEquipmentRequest,
    context: CurrentCompany,
    db: DbSession,
) -> HrEquipmentResponse:
    """Update equipment details or record ``returned_on`` during offboarding.

    Refusals: 404 ``hr_equipment_not_found``; 422 ``invalid_hr_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_equipment(
        db,
        company=context.company,
        equipment_id=equipment_id,
        item_name=payload.item_name,
        serial_number=payload.serial_number,
        handed_out_on=payload.handed_out_on,
        returned_on=payload.returned_on,
        clear_returned_on=payload.clear_returned_on,
        value_nok=payload.value_nok,
        notes=payload.notes,
    )
    return _equipment_response(row)


@router.delete(
    "/companies/{company_id}/hr/utstyr/{equipment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an equipment handover record",
    openapi_extra=key_write("slette utstyrsregistrering"),
)
async def delete_hr_equipment(
    equipment_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete an equipment handover record.

    Refusals: 404 ``hr_equipment_not_found``. Needs ``ledger:write``; keys need
    ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_equipment(db, company=context.company, equipment_id=equipment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
