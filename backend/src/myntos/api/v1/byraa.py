"""HTTP API routes for the Accounting Bureau Workspace (byråfunksjonalitet).

Exposes company-scoped endpoints under ``/api/v1/companies/{company_id}/byraa``:

- **AML / KYC (hvitvaskingsloven)**: customer due-diligence status, risk level,
  beneficial owners (reelle rettighetshavere), PEP/sanctions screening, and review
  scheduling.
- **Oppdragsavtaler (GRFS engagement letters)**: CRUD plus pure-Python A4 PDF
  download.
- **Kvalitetskontroll-sjekklister**: period and year-end checklists with 1-click
  Norwegian starter templates (``mva``, ``lonn``, ``maaned``, ``arsoppgjor``) and
  per-item completion tracking.
- **Bilagskommentarer**: review comments attached to posted ledger vouchers with
  resolve/reopen workflow.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.files import file_response
from myntos.core.clock import as_utc
from myntos.core.formatting import filename_orgnr
from myntos.domain.byraa import service as byraa_service
from myntos.domain.byraa.models import (
    AmlKycCheck,
    ClientChecklist,
    ClientChecklistItem,
    EngagementLetter,
)
from myntos.domain.identity.access import Permission, require_permission

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/companies/{company_id}/byraa",
    tags=["byraa"],
)


# --- Schemas ------------------------------------------------------------------


class AmlCheckResponse(BaseModel):
    """Single AML/KYC due-diligence record under hvitvaskingsloven."""

    id: int
    company_id: int
    risk_level: Literal["lav", "middels", "hoy"]
    identity_verified: bool
    beneficial_owners_verified: bool
    pep_screened: bool
    pep_flagged: bool
    sanctions_screened: bool
    purpose_of_relationship: str
    beneficial_owners_summary: str
    assessment_notes: str
    reviewed_at: datetime
    next_review_due: date
    reviewed_by_user_id: int | None


class AmlStatusResponse(BaseModel):
    """Summary of the company's current AML/KYC compliance state plus history."""

    company_id: int
    status: Literal["mangler", "ufullstendig", "utlopt", "forhoyet", "godkjent"]
    is_complete: bool
    is_overdue: bool
    latest: AmlCheckResponse | None
    checks: list[AmlCheckResponse]


class CreateAmlCheckRequest(BaseModel):
    """Create a new AML/KYC risk assessment for the client company."""

    risk_level: Literal["lav", "middels", "hoy"] = "lav"
    identity_verified: bool = False
    beneficial_owners_verified: bool = False
    pep_screened: bool = False
    pep_flagged: bool = False
    sanctions_screened: bool = False
    purpose_of_relationship: str = Field(default="", max_length=500)
    beneficial_owners_summary: str = Field(default="", max_length=1000)
    assessment_notes: str = Field(default="", max_length=2000)
    next_review_due: date | None = None


class UpdateAmlCheckRequest(BaseModel):
    """Partial update to an existing AML/KYC record."""

    risk_level: Literal["lav", "middels", "hoy"] | None = None
    identity_verified: bool | None = None
    beneficial_owners_verified: bool | None = None
    pep_screened: bool | None = None
    pep_flagged: bool | None = None
    sanctions_screened: bool | None = None
    purpose_of_relationship: str | None = Field(default=None, max_length=500)
    beneficial_owners_summary: str | None = Field(default=None, max_length=1000)
    assessment_notes: str | None = Field(default=None, max_length=2000)
    next_review_due: date | None = None


class EngagementLetterResponse(BaseModel):
    """GRFS-compliant Norwegian engagement letter (oppdragsavtale)."""

    id: int
    company_id: int
    firm_name: str
    firm_orgnr: str
    accountant_name: str
    client_signer_name: str
    scope_bookkeeping: bool
    scope_vat: bool
    scope_payroll: bool
    scope_year_end: bool
    scope_advisory: bool
    monthly_fee_nok: Decimal | None
    hourly_rate_nok: Decimal | None
    effective_from: date
    status: Literal["utkast", "sendt", "signert", "avsluttet"]
    signed_at: datetime | None
    notes: str
    created_by_user_id: int | None
    created_at: datetime


class CreateEngagementLetterRequest(BaseModel):
    """Create a new GRFS engagement letter for the client company."""

    firm_name: str = Field(min_length=1, max_length=200)
    firm_orgnr: str = Field(min_length=9, max_length=15)
    accountant_name: str = Field(min_length=1, max_length=160)
    client_signer_name: str = Field(default="", max_length=160)
    scope_bookkeeping: bool = True
    scope_vat: bool = True
    scope_payroll: bool = False
    scope_year_end: bool = True
    scope_advisory: bool = False
    monthly_fee_nok: Decimal | None = None
    hourly_rate_nok: Decimal | None = None
    effective_from: date
    status: Literal["utkast", "sendt", "signert", "avsluttet"] = "utkast"
    notes: str = Field(default="", max_length=2000)


class UpdateEngagementLetterRequest(BaseModel):
    """Update fields or signing status on an existing engagement letter."""

    firm_name: str | None = Field(default=None, max_length=200)
    firm_orgnr: str | None = Field(default=None, max_length=15)
    accountant_name: str | None = Field(default=None, max_length=160)
    client_signer_name: str | None = Field(default=None, max_length=160)
    scope_bookkeeping: bool | None = None
    scope_vat: bool | None = None
    scope_payroll: bool | None = None
    scope_year_end: bool | None = None
    scope_advisory: bool | None = None
    monthly_fee_nok: Decimal | None = None
    hourly_rate_nok: Decimal | None = None
    effective_from: date | None = None
    status: Literal["utkast", "sendt", "signert", "avsluttet"] | None = None
    notes: str | None = Field(default=None, max_length=2000)


class ChecklistItemResponse(BaseModel):
    """One checkable item inside a quality-control checklist."""

    id: int
    company_id: int
    checklist_id: int
    title: str
    sort_order: int
    completed: bool
    completed_at: datetime | None
    completed_by_user_id: int | None
    note: str


class ChecklistResponse(BaseModel):
    """Period or year-end quality-control checklist with progress counters."""

    id: int
    company_id: int
    period_label: str
    checklist_kind: Literal["mva", "lonn", "maaned", "arsoppgjor", "egendefinert"]
    title: str
    due_date: date | None
    status: Literal["apen", "ferdig"]
    completed_count: int
    total_count: int
    created_by_user_id: int | None
    created_at: datetime
    items: list[ChecklistItemResponse]


class ChecklistTemplateInfo(BaseModel):
    """Metadata for a built-in Norwegian starter checklist template."""

    kind: str
    default_title: str
    description: str
    item_count: int


class ChecklistListResponse(BaseModel):
    """Company checklists plus built-in Norwegian starter templates."""

    company_id: int
    checklists: list[ChecklistResponse]
    templates: list[ChecklistTemplateInfo]


class CreateChecklistRequest(BaseModel):
    """Create a quality-control checklist from a starter template or custom items."""

    period_label: str = Field(min_length=1, max_length=40)
    checklist_kind: Literal["mva", "lonn", "maaned", "arsoppgjor", "egendefinert"] = "maaned"
    title: str | None = Field(default=None, max_length=200)
    due_date: date | None = None
    use_template: bool = True
    items: list[str] = Field(default_factory=list, max_length=50)


class UpdateChecklistRequest(BaseModel):
    """Update checklist title, period label, due date, or status."""

    title: str | None = Field(default=None, max_length=200)
    period_label: str | None = Field(default=None, max_length=40)
    due_date: date | None = None
    status: Literal["apen", "ferdig"] | None = None


class CreateChecklistItemRequest(BaseModel):
    """Append a step to an existing quality-control checklist."""

    title: str = Field(min_length=1, max_length=240)
    note: str = Field(default="", max_length=1000)


class UpdateChecklistItemRequest(BaseModel):
    """Toggle completion or update text/note on a checklist item."""

    title: str | None = Field(default=None, max_length=240)
    completed: bool | None = None
    note: str | None = Field(default=None, max_length=1000)


class VoucherCommentResponse(BaseModel):
    """Review comment or client follow-up note attached to a posted voucher."""

    id: int
    company_id: int
    transaction_pk: int
    voucher_no: str
    voucher_date: date
    voucher_description: str
    author_user_id: int | None
    author_name: str | None
    body: str
    resolved: bool
    resolved_by_user_id: int | None
    resolved_by_name: str | None
    resolved_at: datetime | None
    created_at: datetime


class CreateVoucherCommentRequest(BaseModel):
    """Attach a review comment to a posted voucher in this company."""

    transaction_pk: int = Field(ge=1)
    body: str = Field(min_length=1, max_length=2000)


class UpdateVoucherCommentRequest(BaseModel):
    """Edit body text or resolve/reopen an existing voucher comment."""

    body: str | None = Field(default=None, max_length=2000)
    resolved: bool | None = None


# --- Converters ---------------------------------------------------------------


def _aml_response(row: AmlKycCheck) -> AmlCheckResponse:
    return AmlCheckResponse(
        id=row.id,
        company_id=row.company_id,
        risk_level=row.risk_level,
        identity_verified=row.identity_verified,
        beneficial_owners_verified=row.beneficial_owners_verified,
        pep_screened=row.pep_screened,
        pep_flagged=row.pep_flagged,
        sanctions_screened=row.sanctions_screened,
        purpose_of_relationship=row.purpose_of_relationship,
        beneficial_owners_summary=row.beneficial_owners_summary,
        assessment_notes=row.assessment_notes,
        reviewed_at=as_utc(row.reviewed_at),
        next_review_due=row.next_review_due,
        reviewed_by_user_id=row.reviewed_by_user_id,
    )


def _letter_response(row: EngagementLetter) -> EngagementLetterResponse:
    return EngagementLetterResponse(
        id=row.id,
        company_id=row.company_id,
        firm_name=row.firm_name,
        firm_orgnr=row.firm_orgnr,
        accountant_name=row.accountant_name,
        client_signer_name=row.client_signer_name,
        scope_bookkeeping=row.scope_bookkeeping,
        scope_vat=row.scope_vat,
        scope_payroll=row.scope_payroll,
        scope_year_end=row.scope_year_end,
        scope_advisory=row.scope_advisory,
        monthly_fee_nok=row.monthly_fee_nok,
        hourly_rate_nok=row.hourly_rate_nok,
        effective_from=row.effective_from,
        status=row.status,
        signed_at=as_utc(row.signed_at) if row.signed_at is not None else None,
        notes=row.notes,
        created_by_user_id=row.created_by_user_id,
        created_at=as_utc(row.created_at),
    )


def _item_response(item: ClientChecklistItem) -> ChecklistItemResponse:
    return ChecklistItemResponse(
        id=item.id,
        company_id=item.company_id,
        checklist_id=item.checklist_id,
        title=item.title,
        sort_order=item.sort_order,
        completed=item.completed,
        completed_at=as_utc(item.completed_at) if item.completed_at is not None else None,
        completed_by_user_id=item.completed_by_user_id,
        note=item.note,
    )


def _checklist_response(checklist: ClientChecklist) -> ChecklistResponse:
    items = [_item_response(item) for item in checklist.items]
    completed_count = sum(1 for item in items if item.completed)
    return ChecklistResponse(
        id=checklist.id,
        company_id=checklist.company_id,
        period_label=checklist.period_label,
        checklist_kind=checklist.checklist_kind,
        title=checklist.title,
        due_date=checklist.due_date,
        status=checklist.status,
        completed_count=completed_count,
        total_count=len(items),
        created_by_user_id=checklist.created_by_user_id,
        created_at=as_utc(checklist.created_at),
        items=items,
    )


def _comment_response(view: byraa_service.VoucherCommentView) -> VoucherCommentResponse:
    c = view.comment
    return VoucherCommentResponse(
        id=c.id,
        company_id=c.company_id,
        transaction_pk=c.transaction_pk,
        voucher_no=view.voucher_no,
        voucher_date=view.voucher_date,
        voucher_description=view.voucher_description,
        author_user_id=c.author_user_id,
        author_name=view.author_name,
        body=c.body,
        resolved=c.resolved,
        resolved_by_user_id=c.resolved_by_user_id,
        resolved_by_name=view.resolved_by_name,
        resolved_at=as_utc(c.resolved_at) if c.resolved_at is not None else None,
        created_at=as_utc(c.created_at),
    )


# --- AML / KYC endpoints ------------------------------------------------------


@router.get("/aml", summary="Get AML/KYC compliance status and history", openapi_extra=KEY_READ)
async def byraa_get_aml_status(context: CurrentCompany, db: DbSession) -> AmlStatusResponse:
    """Return the client company's AML/KYC compliance status under hvitvaskingsloven.

    Norwegian accounting firms (statsautoriserte regnskapsførere) are reporting
    entities under hvitvaskingsloven and must document customer identity
    verification, beneficial owners (reelle rettighetshavere), PEP/sanctions
    screening, purpose of the business relationship, risk level (``lav``,
    ``middels``, ``hoy``), and periodic review dates. Returns computed status
    ``mangler``, ``ufullstendig``, ``utlopt``, ``forhoyet``, or ``godkjent``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    summary = await byraa_service.get_aml_status(db, company=context.company)
    return AmlStatusResponse(
        company_id=summary.company_id,
        status=summary.status,
        is_complete=summary.is_complete,
        is_overdue=summary.is_overdue,
        latest=_aml_response(summary.latest) if summary.latest is not None else None,
        checks=[_aml_response(row) for row in summary.checks],
    )


@router.post(
    "/aml",
    status_code=status.HTTP_201_CREATED,
    summary="Create AML/KYC due-diligence record",
    openapi_extra=key_write("registrere en hvitvaskingskontroll (AML/KYC)"),
)
async def byraa_create_aml_check(
    payload: CreateAmlCheckRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AmlCheckResponse:
    """Record a new customer due-diligence (AML/KYC) assessment for the company.

    If ``next_review_due`` is omitted, Myntos sets a default review interval
    matching the chosen risk level (1 year for ``hoy``, 2 years for ``middels``,
    3 years for ``lav``). Setting ``pep_flagged=true`` requires
    ``pep_screened=true``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await byraa_service.create_aml_check(
        db,
        company=context.company,
        reviewed_by_user_id=user.id,
        risk_level=payload.risk_level,
        identity_verified=payload.identity_verified,
        beneficial_owners_verified=payload.beneficial_owners_verified,
        pep_screened=payload.pep_screened,
        pep_flagged=payload.pep_flagged,
        sanctions_screened=payload.sanctions_screened,
        purpose_of_relationship=payload.purpose_of_relationship,
        beneficial_owners_summary=payload.beneficial_owners_summary,
        assessment_notes=payload.assessment_notes,
        next_review_due=payload.next_review_due,
    )
    return _aml_response(row)


@router.patch(
    "/aml/{check_id}",
    summary="Update AML/KYC due-diligence record",
    openapi_extra=key_write("oppdatere en hvitvaskingskontroll (AML/KYC)"),
)
async def byraa_update_aml_check(
    check_id: int,
    payload: UpdateAmlCheckRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AmlCheckResponse:
    """Update an existing AML/KYC record strictly within the active company.

    Returns 404 ``aml_check_not_found`` if ``check_id`` does not belong to
    ``company_id``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await byraa_service.update_aml_check(
        db,
        company=context.company,
        check_id=check_id,
        reviewed_by_user_id=user.id,
        risk_level=payload.risk_level,
        identity_verified=payload.identity_verified,
        beneficial_owners_verified=payload.beneficial_owners_verified,
        pep_screened=payload.pep_screened,
        pep_flagged=payload.pep_flagged,
        sanctions_screened=payload.sanctions_screened,
        purpose_of_relationship=payload.purpose_of_relationship,
        beneficial_owners_summary=payload.beneficial_owners_summary,
        assessment_notes=payload.assessment_notes,
        next_review_due=payload.next_review_due,
    )
    return _aml_response(row)


@router.delete(
    "/aml/{check_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete AML/KYC due-diligence record",
    openapi_extra=key_write("slette en hvitvaskingskontroll"),
)
async def byraa_delete_aml_check(check_id: int, context: CurrentCompany, db: DbSession) -> None:
    """Delete an AML/KYC due-diligence record (`hvitvaskingskontroll`) belonging to ``company_id``.

    Returns 404 ``aml_check_not_found`` when ``check_id`` does not exist in this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await byraa_service.delete_aml_check(db, company=context.company, check_id=check_id)


# --- Engagement letter (oppdragsavtale) endpoints -----------------------------


@router.get(
    "/oppdragsavtaler",
    summary="List GRFS engagement letters (oppdragsavtaler)",
    openapi_extra=KEY_READ,
)
async def byraa_list_engagement_letters(
    context: CurrentCompany, db: DbSession
) -> list[EngagementLetterResponse]:
    """List every GRFS engagement letter (`oppdragsavtale`) registered for the client company,
    newest first.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await byraa_service.list_engagement_letters(db, company=context.company)
    return [_letter_response(row) for row in rows]


@router.post(
    "/oppdragsavtaler",
    status_code=status.HTTP_201_CREATED,
    summary="Create GRFS engagement letter",
    openapi_extra=key_write("opprette en oppdragsavtale"),
)
async def byraa_create_engagement_letter(
    payload: CreateEngagementLetterRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> EngagementLetterResponse:
    """Create a GRFS-compliant Norwegian engagement letter (oppdragsavtale).

    Validates the accounting firm's 9-digit Norwegian organization number
    (Mod-11 check digit), requires at least one service scope checkbox, and
    keeps monthly/hourly NOK fees in exact ``Decimal`` øre precision.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await byraa_service.create_engagement_letter(
        db,
        company=context.company,
        created_by_user_id=user.id,
        firm_name=payload.firm_name,
        firm_orgnr=payload.firm_orgnr,
        accountant_name=payload.accountant_name,
        client_signer_name=payload.client_signer_name,
        scope_bookkeeping=payload.scope_bookkeeping,
        scope_vat=payload.scope_vat,
        scope_payroll=payload.scope_payroll,
        scope_year_end=payload.scope_year_end,
        scope_advisory=payload.scope_advisory,
        monthly_fee_nok=payload.monthly_fee_nok,
        hourly_rate_nok=payload.hourly_rate_nok,
        effective_from=payload.effective_from,
        status=payload.status,
        notes=payload.notes,
    )
    return _letter_response(row)


@router.patch(
    "/oppdragsavtaler/{letter_id}",
    summary="Update GRFS engagement letter",
    openapi_extra=key_write("oppdatere en oppdragsavtale"),
)
async def byraa_update_engagement_letter(
    letter_id: int,
    payload: UpdateEngagementLetterRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EngagementLetterResponse:
    """Update an engagement letter's scope, pricing, or signing status.

    Transitioning ``status`` to ``signert`` stamps ``signed_at`` automatically.
    Returns 404 ``engagement_letter_not_found`` for another company's id.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    row = await byraa_service.update_engagement_letter(
        db,
        company=context.company,
        letter_id=letter_id,
        firm_name=payload.firm_name,
        firm_orgnr=payload.firm_orgnr,
        accountant_name=payload.accountant_name,
        client_signer_name=payload.client_signer_name,
        scope_bookkeeping=payload.scope_bookkeeping,
        scope_vat=payload.scope_vat,
        scope_payroll=payload.scope_payroll,
        scope_year_end=payload.scope_year_end,
        scope_advisory=payload.scope_advisory,
        monthly_fee_nok=payload.monthly_fee_nok,
        update_monthly_fee="monthly_fee_nok" in fields,
        hourly_rate_nok=payload.hourly_rate_nok,
        update_hourly_rate="hourly_rate_nok" in fields,
        effective_from=payload.effective_from,
        status=payload.status,
        notes=payload.notes,
    )
    return _letter_response(row)


@router.delete(
    "/oppdragsavtaler/{letter_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete GRFS engagement letter",
    openapi_extra=key_write("slette en oppdragsavtale"),
)
async def byraa_delete_engagement_letter(
    letter_id: int, context: CurrentCompany, db: DbSession
) -> None:
    """Delete a GRFS engagement letter (`oppdragsavtale`) belonging strictly to ``company_id``.

    Returns 404 ``engagement_letter_not_found`` if ``letter_id`` belongs to another company.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await byraa_service.delete_engagement_letter(db, company=context.company, letter_id=letter_id)


@router.get(
    "/oppdragsavtaler/{letter_id}/pdf",
    summary="Download GRFS engagement letter A4 PDF",
    openapi_extra=KEY_READ,
)
async def byraa_download_engagement_letter_pdf(
    letter_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Generate and return a print-ready A4 Norwegian Oppdragsavtale (GRFS) PDF.

    Built with Myntos's pure-Python PDF engine and returned with
    ``Content-Type: application/pdf``. Returns 404 if ``letter_id`` does not
    belong to ``company_id``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    letter, pdf_bytes = await byraa_service.build_engagement_letter_pdf(
        db, company=context.company, letter_id=letter_id
    )
    filename = (
        f"oppdragsavtale-{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
        f"-{letter.id}.pdf"
    )
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=filename,
        fallback="oppdragsavtale.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


# --- Quality-control checklists -----------------------------------------------


@router.get(
    "/sjekklister",
    summary="List quality-control checklists and starter templates",
    openapi_extra=KEY_READ,
)
async def byraa_list_checklists(
    context: CurrentCompany,
    db: DbSession,
    kind: str | None = Query(default=None),
    period_label: str | None = Query(default=None),
) -> ChecklistListResponse:
    """List GRFS quality-control checklists for the company plus starter templates.

    Optional query filters ``kind`` (``mva``, ``lonn``, ``maaned``, ``arsoppgjor``,
    ``egendefinert``) and ``period_label`` narrow the returned list.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await byraa_service.list_checklists(
        db,
        company=context.company,
        checklist_kind=kind,
        period_label=period_label,
    )
    templates = [
        ChecklistTemplateInfo(
            kind=tpl.kind,
            default_title=tpl.default_title,
            description=tpl.description,
            item_count=len(tpl.items),
        )
        for tpl in byraa_service.CHECKLIST_TEMPLATES.values()
    ]
    return ChecklistListResponse(
        company_id=context.company.id,
        checklists=[_checklist_response(row) for row in rows],
        templates=templates,
    )


@router.post(
    "/sjekklister",
    status_code=status.HTTP_201_CREATED,
    summary="Create quality-control checklist",
    openapi_extra=key_write("opprette en kvalitetskontroll-sjekkliste"),
)
async def byraa_create_checklist(
    payload: CreateChecklistRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ChecklistResponse:
    """Create a period or year-end quality-control checklist.

    When ``use_template=true`` (the default) and ``items`` is empty, Myntos
    pre-populates the Norwegian starter steps for ``mva``, ``lonn``, ``maaned``,
    or ``arsoppgjor``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await byraa_service.create_checklist(
        db,
        company=context.company,
        created_by_user_id=user.id,
        period_label=payload.period_label,
        checklist_kind=payload.checklist_kind,
        title=payload.title,
        due_date=payload.due_date,
        use_template=payload.use_template,
        items=payload.items,
    )
    return _checklist_response(row)


@router.patch(
    "/sjekklister/{checklist_id}",
    summary="Update quality-control checklist",
    openapi_extra=key_write("oppdatere en sjekkliste"),
)
async def byraa_update_checklist(
    checklist_id: int,
    payload: UpdateChecklistRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ChecklistResponse:
    """Update a quality-control checklist's title, period label, due date, or open/done
    (`apen`/`ferdig`) status.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    row = await byraa_service.update_checklist(
        db,
        company=context.company,
        checklist_id=checklist_id,
        title=payload.title,
        period_label=payload.period_label,
        due_date=payload.due_date,
        update_due_date="due_date" in fields,
        status=payload.status,
    )
    return _checklist_response(row)


@router.delete(
    "/sjekklister/{checklist_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete quality-control checklist",
    openapi_extra=key_write("slette en sjekkliste"),
)
async def byraa_delete_checklist(checklist_id: int, context: CurrentCompany, db: DbSession) -> None:
    """Delete a quality-control checklist and all its items strictly within ``company_id``."""
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await byraa_service.delete_checklist(db, company=context.company, checklist_id=checklist_id)


@router.post(
    "/sjekklister/{checklist_id}/punkter",
    status_code=status.HTTP_201_CREATED,
    summary="Add item to quality-control checklist",
    openapi_extra=key_write("legge til et punkt i en sjekkliste"),
)
async def byraa_add_checklist_item(
    checklist_id: int,
    payload: CreateChecklistItemRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ChecklistResponse:
    """Append a custom control step (`sjekklistepunkt`) to an existing GRFS quality-control
    checklist.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await byraa_service.add_checklist_item(
        db,
        company=context.company,
        checklist_id=checklist_id,
        title=payload.title,
        note=payload.note,
    )
    return _checklist_response(row)


@router.patch(
    "/sjekklister/{checklist_id}/punkter/{item_id}",
    summary="Toggle or edit checklist item",
    openapi_extra=key_write("oppdatere eller huke av et sjekklistepunkt"),
)
async def byraa_update_checklist_item(
    checklist_id: int,
    item_id: int,
    payload: UpdateChecklistItemRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ChecklistResponse:
    """Mark a checklist item completed/uncompleted or update its text/note.

    Automatically sets the parent checklist status to ``ferdig`` when every item
    is checked off, and back to ``apen`` if an item is unchecked.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await byraa_service.update_checklist_item(
        db,
        company=context.company,
        checklist_id=checklist_id,
        item_id=item_id,
        actor_user_id=user.id,
        title=payload.title,
        completed=payload.completed,
        note=payload.note,
    )
    return _checklist_response(row)


@router.delete(
    "/sjekklister/{checklist_id}/punkter/{item_id}",
    summary="Delete checklist item",
    openapi_extra=key_write("slette et sjekklistepunkt"),
)
async def byraa_delete_checklist_item(
    checklist_id: int,
    item_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> ChecklistResponse:
    """Delete one item from a quality-control checklist and return the updated checklist."""
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await byraa_service.delete_checklist_item(
        db,
        company=context.company,
        checklist_id=checklist_id,
        item_id=item_id,
    )
    return _checklist_response(row)


# --- Voucher comments (bilagskommentarer) -------------------------------------


@router.get(
    "/bilagskommentarer",
    summary="List voucher review comments",
    openapi_extra=KEY_READ,
)
async def byraa_list_voucher_comments(
    context: CurrentCompany,
    db: DbSession,
    transaction_pk: int | None = Query(default=None, ge=1),
    unresolved_only: bool = Query(default=False),
) -> list[VoucherCommentResponse]:
    """List review comments attached to posted vouchers in the company.

    Filter by ``transaction_pk`` to inspect comments on a single voucher, or
    ``unresolved_only=true`` to view open questions awaiting client clarification.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    views = await byraa_service.list_voucher_comments(
        db,
        company=context.company,
        transaction_pk=transaction_pk,
        unresolved_only=unresolved_only,
    )
    return [_comment_response(view) for view in views]


@router.post(
    "/bilagskommentarer",
    status_code=status.HTTP_201_CREATED,
    summary="Add comment on a posted voucher",
    openapi_extra=key_write("legge til en bilagskommentar"),
)
async def byraa_create_voucher_comment(
    payload: CreateVoucherCommentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> VoucherCommentResponse:
    """Attach an accountant/client review comment to a posted voucher.

    Posted ledger vouchers remain immutable under bokføringsloven; comments live
    in a separate table linked to ``gl_transaction.id`` and verified against
    ``company_id`` (returning 404 if the voucher belongs to another company).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await byraa_service.create_voucher_comment(
        db,
        company=context.company,
        transaction_pk=payload.transaction_pk,
        author_user_id=user.id,
        body=payload.body,
    )
    return _comment_response(view)


@router.patch(
    "/bilagskommentarer/{comment_id}",
    summary="Edit or resolve voucher comment",
    openapi_extra=key_write("oppdatere eller avklare en bilagskommentar"),
)
async def byraa_update_voucher_comment(
    comment_id: int,
    payload: UpdateVoucherCommentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> VoucherCommentResponse:
    """Update a voucher review comment (`bilagskommentar`) body or mark it resolved/unresolved."""
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await byraa_service.update_voucher_comment(
        db,
        company=context.company,
        comment_id=comment_id,
        actor_user_id=user.id,
        body=payload.body,
        resolved=payload.resolved,
    )
    return _comment_response(view)


@router.delete(
    "/bilagskommentarer/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete voucher comment",
    openapi_extra=key_write("slette en bilagskommentar"),
)
async def byraa_delete_voucher_comment(
    comment_id: int, context: CurrentCompany, db: DbSession
) -> None:
    """Delete a voucher review comment (`bilagskommentar`) strictly belonging to ``company_id``
    without altering the ledger voucher.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await byraa_service.delete_voucher_comment(db, company=context.company, comment_id=comment_id)
