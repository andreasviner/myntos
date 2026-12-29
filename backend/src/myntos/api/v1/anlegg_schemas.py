"""Pydantic schemas and response serializers for :mod:`myntos.api.v1.anlegg`."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_validator

from myntos.api.v1._findings import FindingResponse as FindingResponse
from myntos.api.v1._findings import localize_findings as _findings
from myntos.domain.anlegg import avskrivning, register, rules, saldo
from myntos.domain.anlegg.models import FixedAsset, FixedAssetOpening
from myntos.domain.ledger.models import Transaction

_ZERO = Decimal("0.00")
_MAX_PG_INT32 = 2_147_483_647
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _reject_control_values(value: Any) -> None:
    if isinstance(value, str):
        if _CTRL_CHARS_RE.search(value):
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_control_values(k)
            _reject_control_values(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_control_values(item)


class _SafeRequestModel(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_control_chars(cls, data: Any) -> Any:
        _reject_control_values(data)
        return data


class AssetRequest(_SafeRequestModel):
    description: str = Field(min_length=1, max_length=255)
    saldogruppe: str = Field(min_length=1, max_length=16)
    account_number: str | None = Field(default=None, max_length=32)
    acquired_on: date | None = None
    cost: Decimal | None = None
    grant: Decimal = _ZERO
    grant_reduces_cost: bool = True
    rate_variant: str | None = Field(default=None, max_length=32)
    voucher_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    building_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    opening_value: Decimal | None = None
    useful_life_years: int | None = None
    accounting_depreciation_method: str = Field(
        default=rules.ACCOUNTING_METHOD_SALDO, max_length=24
    )
    useful_life_months: int | None = Field(default=None, ge=1, le=1200)
    residual_value: Decimal = Field(default=_ZERO, ge=0)
    depreciation_start_date: date | None = None
    note: str | None = Field(default=None, max_length=1000)

    def to_domain(self) -> register.AssetInput:
        return register.AssetInput(
            description=self.description,
            saldogruppe=self.saldogruppe,
            account_number=self.account_number,
            acquired_on=self.acquired_on,
            cost=self.cost,
            grant=self.grant,
            grant_reduces_cost=self.grant_reduces_cost,
            rate_variant=self.rate_variant,
            transaction_pk=self.voucher_id,
            building_id=self.building_id,
            opening_value=self.opening_value,
            useful_life_years=self.useful_life_years,
            accounting_depreciation_method=self.accounting_depreciation_method,
            useful_life_months=self.useful_life_months,
            residual_value=self.residual_value,
            depreciation_start_date=self.depreciation_start_date,
            note=self.note,
        )


class AssetPatchRequest(_SafeRequestModel):
    """Only the fields sent are changed; ``null`` clears an optional one."""

    description: str | None = Field(default=None, min_length=1, max_length=255)
    saldogruppe: str | None = Field(default=None, max_length=16)
    account_number: str | None = Field(default=None, max_length=32)
    acquired_on: date | None = None
    cost: Decimal | None = None
    grant: Decimal | None = None
    grant_reduces_cost: bool | None = None
    rate_variant: str | None = Field(default=None, max_length=32)
    voucher_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    building_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    opening_value: Decimal | None = None
    useful_life_years: int | None = None
    accounting_depreciation_method: str | None = Field(default=None, max_length=24)
    useful_life_months: int | None = Field(default=None, ge=1, le=1200)
    residual_value: Decimal | None = Field(default=None, ge=0)
    depreciation_start_date: date | None = None
    note: str | None = Field(default=None, max_length=1000)

    def to_patch(self) -> register.AssetPatchInput:
        return register.AssetPatchInput(
            description=self.description,
            saldogruppe=self.saldogruppe,
            account_number=self.account_number,
            acquired_on=self.acquired_on,
            cost=self.cost,
            grant=self.grant,
            grant_reduces_cost=self.grant_reduces_cost,
            rate_variant=self.rate_variant,
            transaction_pk=self.voucher_id,
            building_id=self.building_id,
            opening_value=self.opening_value,
            useful_life_years=self.useful_life_years,
            accounting_depreciation_method=self.accounting_depreciation_method,
            useful_life_months=self.useful_life_months,
            residual_value=self.residual_value,
            depreciation_start_date=self.depreciation_start_date,
            note=self.note,
        )


class AssetResponse(BaseModel):
    company_id: int
    id: int
    description: str
    saldogruppe: str
    saldogruppe_label: str
    rate_variant: str | None
    account_number: str
    acquired_on: date
    cost: Decimal
    grant: Decimal
    grant_reduces_cost: bool
    voucher_id: int | None
    building_id: int | None
    opening_year: int | None
    opening_value: Decimal | None
    useful_life_years: int | None
    accounting_depreciation_method: str
    useful_life_months: int | None
    residual_value: Decimal
    depreciation_start_date: date | None
    disposed_on: date | None
    disposal_proceeds: Decimal | None
    note: str | None
    saldo_key: str
    created_at: datetime | None


def asset_response(company_id: int, asset: FixedAsset) -> AssetResponse:
    return AssetResponse(
        company_id=company_id,
        id=asset.id,
        description=asset.description,
        saldogruppe=asset.saldogruppe,
        saldogruppe_label=rules.GROUP_LABELS[rules.Saldogruppe(asset.saldogruppe)],
        rate_variant=asset.rate_variant,
        account_number=asset.account_number,
        acquired_on=asset.acquired_on,
        cost=asset.cost,
        grant=asset.grant,
        grant_reduces_cost=asset.grant_reduces_cost,
        voucher_id=asset.transaction_pk,
        building_id=asset.building_id,
        opening_year=asset.opening_year,
        opening_value=asset.opening_value,
        useful_life_years=asset.useful_life_years,
        accounting_depreciation_method=asset.accounting_depreciation_method,
        useful_life_months=asset.useful_life_months,
        residual_value=asset.residual_value,
        depreciation_start_date=asset.depreciation_start_date,
        disposed_on=asset.disposed_on,
        disposal_proceeds=asset.disposal_proceeds,
        note=asset.note,
        saldo_key=saldo.saldo_key(asset),
        created_at=asset.created_at,
    )


class OpeningRow(_SafeRequestModel):
    saldogruppe: str = Field(min_length=1, max_length=16)
    amount: Decimal
    account_number: str | None = Field(default=None, max_length=32)
    building_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)


class OpeningsRequest(_SafeRequestModel):
    aar: int = Field(ge=2000, le=2100)
    rows: list[OpeningRow] = Field(max_length=200)


class OpeningResponse(OpeningRow):
    id: int
    year: int


def opening_response(row: FixedAssetOpening) -> OpeningResponse:
    return OpeningResponse(
        id=row.id,
        year=row.year,
        saldogruppe=row.saldogruppe,
        amount=row.amount,
        account_number=row.account_number,
        building_id=row.building_id,
    )


class GroupResponse(BaseModel):
    code: str
    label: str
    rate: Decimal | None
    collective: bool


class VariantResponse(BaseModel):
    code: str
    label: str
    rate: Decimal


class RegisterResponse(BaseModel):
    company_id: int
    start_year: int | None
    assets: list[AssetResponse]
    openings: list[OpeningResponse]
    groups: list[GroupResponse]
    variants: list[VariantResponse]
    capitalisation_limit: Decimal | None


class DisposalRequest(BaseModel):
    disposed_on: date
    proceeds: Decimal = _ZERO


class AccountShareResponse(BaseModel):
    account_number: str
    basis: Decimal
    depreciation: Decimal
    income: Decimal
    settled_gain: Decimal


class SaldoResponse(BaseModel):
    key: str
    saldogruppe: str
    label: str
    asset_id: int | None
    rate_variant: str | None
    rate: Decimal | None
    opening: Decimal
    additions: Decimal
    grants: Decimal
    disposals: Decimal
    basis: Decimal
    max_depreciation: Decimal
    min_income: Decimal
    depreciation: Decimal
    income: Decimal
    to_gain_loss_account: Decimal
    closing: Decimal
    small_rest: bool
    accounts: list[AccountShareResponse]


class GainLossResponse(BaseModel):
    opening: Decimal
    gains: Decimal
    losses: Decimal
    basis: Decimal
    income: Decimal
    deduction: Decimal
    closing: Decimal


class SpecificationResponse(BaseModel):
    company_id: int
    year: int
    start_year: int
    rules_from_year: int | None
    rates_confirmed: bool
    posted: bool
    saldi: list[SaldoResponse]
    gain_loss_account: GainLossResponse
    unposted_years: list[int]


def specification_response(
    company_id: int, spec: saldo.SaldoSpecification
) -> SpecificationResponse:
    return SpecificationResponse(
        company_id=company_id,
        year=spec.year,
        start_year=spec.start_year,
        rules_from_year=spec.rules_from_year,
        rates_confirmed=spec.rates_confirmed,
        posted=spec.posted,
        saldi=[
            SaldoResponse(
                key=s.key,
                saldogruppe=s.saldogruppe.value,
                label=s.label,
                asset_id=s.asset_id,
                rate_variant=s.rate_variant.value if s.rate_variant is not None else None,
                rate=s.rate,
                opening=s.opening,
                additions=s.additions,
                grants=s.grants,
                disposals=s.disposals,
                basis=s.basis,
                max_depreciation=s.max_depreciation,
                min_income=s.min_income,
                depreciation=s.depreciation,
                income=s.income,
                to_gain_loss_account=s.to_gain_loss_account,
                closing=s.closing,
                small_rest=s.small_rest,
                accounts=[
                    AccountShareResponse(
                        account_number=a.account_number,
                        basis=a.basis,
                        depreciation=a.depreciation,
                        income=a.income,
                        settled_gain=a.settled_gain,
                    )
                    for a in s.accounts
                ],
            )
            for s in spec.saldi
        ],
        gain_loss_account=GainLossResponse(
            opening=spec.gain_loss_account.opening,
            gains=spec.gain_loss_account.gains,
            losses=spec.gain_loss_account.losses,
            basis=spec.gain_loss_account.basis,
            income=spec.gain_loss_account.income,
            deduction=spec.gain_loss_account.deduction,
            closing=spec.gain_loss_account.closing,
        ),
        unposted_years=list(spec.unposted_years),
    )


class PlannedLineResponse(BaseModel):
    account_number: str
    description: str
    debit: Decimal
    credit: Decimal
    saldo_key: str
    kind: str


class DepreciationVoucherResponse(BaseModel):
    id: int
    voucher_no: str
    year: int
    transaction_date: date
    posted_at: datetime | None
    is_reversal: bool
    reversed: bool
    corrects_id: int | None
    total: Decimal


def voucher_response(v: avskrivning.DepreciationVoucher) -> DepreciationVoucherResponse:
    return DepreciationVoucherResponse(
        id=v.id,
        voucher_no=v.voucher_no,
        year=v.year,
        transaction_date=v.transaction_date,
        posted_at=v.posted_at,
        is_reversal=v.is_reversal,
        reversed=v.reversed,
        corrects_id=v.corrects_id,
        total=v.total,
    )


class DepreciationPlanResponse(BaseModel):
    company_id: int
    year: int
    specification: SpecificationResponse
    lines: list[PlannedLineResponse]
    total: Decimal
    postable: bool
    findings: list[FindingResponse]
    standing: DepreciationVoucherResponse | None
    history: list[DepreciationVoucherResponse]


def plan_response(company_id: int, plan: avskrivning.DepreciationPlan) -> DepreciationPlanResponse:
    return DepreciationPlanResponse(
        company_id=company_id,
        year=plan.year,
        specification=specification_response(company_id, plan.specification),
        lines=[
            PlannedLineResponse(
                account_number=line.account_number,
                description=line.description,
                debit=line.debit,
                credit=line.credit,
                saldo_key=line.saldo_key,
                kind=line.kind,
            )
            for line in plan.lines
        ],
        total=plan.total,
        postable=plan.postable,
        findings=_findings(plan.findings),
        standing=voucher_response(plan.standing) if plan.standing is not None else None,
        history=[voucher_response(v) for v in plan.history],
    )


class DepreciationRequest(_SafeRequestModel):
    aar: int = Field(ge=2000, le=2100)
    # Saldo key to amount: how much to depreciate where the person takes less
    # than the maximum, or how much of a negative saldo to take to income.
    valg: dict[str, Decimal] = Field(default_factory=dict, max_length=500)


class PostDepreciationRequest(DepreciationRequest):
    # Replacing the standing voucher is something the person has to mean.
    korriger: bool = False


class ReverseDepreciationRequest(BaseModel):
    aar: int = Field(ge=2000, le=2100)


class PostedVoucherResponse(BaseModel):
    company_id: int
    id: int
    voucher_no: str
    transaction_date: date
    description: str
    total: Decimal


def posted_response(company_id: int, transaction: Transaction) -> PostedVoucherResponse:
    return PostedVoucherResponse(
        company_id=company_id,
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        transaction_date=transaction.transaction_date,
        description=transaction.description,
        total=sum((line.debit for line in transaction.lines), _ZERO),
    )
