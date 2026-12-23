"""Pydantic request and response schemas for :mod:`myntos.api.v1.byraa`."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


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
