"""Pydantic request and response schemas for ``avtaler`` endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_validator


def _reject_nul_values(value: Any) -> None:
    """Reject PostgreSQL-illegal NUL bytes in any incoming string field."""
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_nul_values(k)
            _reject_nul_values(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_nul_values(item)


class _NoNulRequest(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_nul_bytes(cls, data: Any) -> Any:
        _reject_nul_values(data)
        return data


# --- Schemas: Contracts -----------------------------------------------------------------


class ContractResponse(BaseModel):
    id: int
    company_id: int
    title: str
    counterparty_name: str
    party_id: int | None
    contract_kind: str
    start_date: date
    end_date: date | None
    notice_days: int
    auto_renews: bool
    annual_value_nok: Decimal | None
    status: str
    notes: str | None
    created_at: datetime


class ContractAlertResponse(BaseModel):
    contract_id: int
    title: str
    counterparty_name: str
    contract_kind: str
    end_date: date
    notice_days: int
    notice_deadline: date
    days_until_notice: int
    days_until_end: int
    auto_renews: bool
    severity: str


class CreateContractRequest(_NoNulRequest):
    title: str = Field(min_length=1, max_length=200)
    counterparty_name: str = Field(min_length=1, max_length=200)
    party_id: int | None = None
    contract_kind: str = Field(default="leverandor", max_length=24)
    start_date: date
    end_date: date | None = None
    notice_days: int = Field(default=90, ge=0, le=3650)
    auto_renews: bool = True
    annual_value_nok: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    status: str = Field(default="aktiv", max_length=24)
    notes: str | None = Field(default=None, max_length=2000)


class UpdateContractRequest(_NoNulRequest):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    counterparty_name: str | None = Field(default=None, min_length=1, max_length=200)
    contract_kind: str | None = Field(default=None, max_length=24)
    end_date: date | None = None
    clear_end_date: bool = False
    notice_days: int | None = Field(default=None, ge=0, le=3650)
    auto_renews: bool | None = None
    annual_value_nok: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    status: str | None = Field(default=None, max_length=24)
    notes: str | None = Field(default=None, max_length=2000)


# --- Schemas: Property Leases -----------------------------------------------------------


class LeaseResponse(BaseModel):
    id: int
    company_id: int
    property_name: str
    unit_label: str
    tenant_party_id: int
    tenant_name: str
    tenant_orgnr: str | None
    start_date: date
    end_date: date | None
    monthly_rent_nok: Decimal
    monthly_shared_cost_nok: Decimal
    vat_applicable: bool
    deposit_amount_nok: Decimal
    deposit_account: str | None
    cpi_base_index: Decimal
    last_adjusted_on: date | None
    active: bool
    created_at: datetime


class CreateLeaseRequest(_NoNulRequest):
    property_name: str = Field(min_length=1, max_length=200)
    unit_label: str = Field(min_length=1, max_length=80)
    tenant_party_id: int
    start_date: date
    end_date: date | None = None
    monthly_rent_nok: Decimal = Field(ge=Decimal("0.00"))
    monthly_shared_cost_nok: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    vat_applicable: bool = False
    deposit_amount_nok: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    deposit_account: str | None = Field(default=None, max_length=16)
    cpi_base_index: Decimal = Field(default=Decimal("100.00"), gt=Decimal("0.00"))
    active: bool = True


class UpdateLeaseRequest(_NoNulRequest):
    property_name: str | None = Field(default=None, min_length=1, max_length=200)
    unit_label: str | None = Field(default=None, min_length=1, max_length=80)
    end_date: date | None = None
    monthly_rent_nok: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    monthly_shared_cost_nok: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    vat_applicable: bool | None = None
    deposit_amount_nok: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    deposit_account: str | None = Field(default=None, max_length=16)
    cpi_base_index: Decimal | None = Field(default=None, gt=Decimal("0.00"))
    active: bool | None = None


class CpiAdjustmentRequest(BaseModel):
    new_cpi_index: Decimal = Field(gt=Decimal("0.00"))
    adjustment_date: date | None = None
    share_percent: Decimal = Field(
        default=Decimal("100.00"), gt=Decimal("0.00"), le=Decimal("100.00")
    )
    bruk: bool = False


class CpiAdjustmentResponse(BaseModel):
    company_id: int
    lease_id: int
    old_monthly_rent_nok: Decimal
    new_monthly_rent_nok: Decimal
    change_nok: Decimal
    change_percent: Decimal
    old_cpi_index: Decimal
    new_cpi_index: Decimal
    share_percent: Decimal
    adjustment_date: date
    applied: bool


class GenerateRentInvoicesRequest(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    due_date: date | None = None
    lease_ids: list[int] | None = Field(default=None, max_length=500)


class RentInvoiceItemResponse(BaseModel):
    lease_id: int
    property_name: str
    unit_label: str
    tenant_party_id: int
    tenant_name: str
    document_id: int
    tax_code: str
    net_amount_nok: Decimal


class GenerateRentInvoicesResponse(BaseModel):
    company_id: int
    year: int
    month: int
    created_count: int
    total_net_nok: Decimal
    items: list[RentInvoiceItemResponse]


# --- Schemas: Control & HMS Checklists --------------------------------------------------


class ChecklistItemResponse(BaseModel):
    id: int
    checklist_id: int
    prompt: str
    result: str
    comment: str | None
    sort_order: int


class ChecklistResponse(BaseModel):
    id: int
    company_id: int
    checklist_kind: str
    title: str
    project_id: int | None
    status: str
    signed_by_name: str | None
    signed_at: datetime | None
    created_at: datetime
    items: list[ChecklistItemResponse]


class CreateChecklistRequest(_NoNulRequest):
    title: str = Field(min_length=1, max_length=200)
    checklist_kind: str = Field(default="hms", max_length=24)
    project_id: int | None = None
    prompts: list[str] = Field(default_factory=list, max_length=100)


class CreateHmsStarterRequest(_NoNulRequest):
    title: str | None = Field(default=None, max_length=200)
    project_id: int | None = None


class UpdateChecklistItemRequest(_NoNulRequest):
    result: str = Field(max_length=24)
    comment: str | None = Field(default=None, max_length=1000)


class SignChecklistRequest(_NoNulRequest):
    signed_by_name: str = Field(min_length=1, max_length=160)
    status: str = Field(default="godkjent", max_length=24)
