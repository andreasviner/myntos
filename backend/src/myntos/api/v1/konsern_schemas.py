"""Request and response schemas for the konsern (group consolidation) API."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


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
