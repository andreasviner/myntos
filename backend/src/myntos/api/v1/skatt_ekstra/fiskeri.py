"""Fishing settlement (11.11% VAT code 32) and farming/production quantity routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_write,
)
from myntos.api.v1.skatt_ekstra.schemas import (
    CreateLineQuantityRequest,
    FishingDeductionRequest,
    FishingSettlementBookResponse,
    FishingSettlementPreviewResponse,
    FishingSettlementRequest,
    LineQuantityResponse,
    PreviewLineResponse,
    QuantitySummaryResponse,
    QuantitySummaryRowResponse,
)
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.skatt_ekstra import fiskeri

router = APIRouter(tags=["utvidet"])


def _fishing_preview_response(
    company_id: int, preview: fiskeri.FishingSettlementPreview
) -> FishingSettlementPreviewResponse:
    return FishingSettlementPreviewResponse(
        company_id=company_id,
        settlement_date=preview.settlement_date,
        sales_org_name=preview.sales_org_name,
        settlement_ref=preview.settlement_ref,
        gross_catch_ex_vat=preview.gross_catch_ex_vat,
        vat_code=preview.vat_code,
        vat_rate=preview.vat_rate,
        vat_amount=preview.vat_amount,
        gross_catch_inc_vat=preview.gross_catch_inc_vat,
        total_deductions=preview.total_deductions,
        net_payout=preview.net_payout,
        catch_kg=preview.catch_kg,
        species_label=preview.species_label,
        lines=[
            PreviewLineResponse(
                account_number=ln.account_number,
                account_name=ln.account_name,
                description=ln.description,
                debit=ln.debit,
                credit=ln.credit,
                tax_code=ln.tax_code,
                tax_amount=ln.tax_amount,
            )
            for ln in preview.lines
        ],
    )


def _to_deductions(items: list[FishingDeductionRequest]) -> list[fiskeri.FishingDeductionInput]:
    return [
        fiskeri.FishingDeductionInput(
            kind=item.kind,
            label=item.label,
            amount=item.amount,
            account_number=item.account_number,
            tax_code=item.tax_code,
        )
        for item in items
    ]


@router.post(
    "/companies/{company_id}/utvidet/fiskeri/oppgjor/forhandsvis",
    summary="Preview fishing settlement voucher (11.11% VAT code 32)",
    openapi_extra=KEY_PREVIEW,
)
async def preview_fishing_settlement(
    payload: FishingSettlementRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FishingSettlementPreviewResponse:
    """Preview a Norwegian fishing settlement voucher (råfisklag / sildelaget).

    Calculates 11.11 % output VAT under merverdiavgiftsloven § 5-5 (SAF-T code
    ``32``), itemizes deductions (``lagavgift``, ``produktavgift``, ``lott``,
    ``annet``), and derives the net bank payout without posting anything.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    preview = await fiskeri.preview_fishing_settlement(
        db,
        company=context.company,
        settlement_date=payload.settlement_date,
        sales_org_name=payload.sales_org_name,
        gross_catch_ex_vat=payload.gross_catch_ex_vat,
        vat_code=payload.vat_code,
        income_account_number=payload.income_account_number,
        bank_account_number=payload.bank_account_number,
        deductions=_to_deductions(payload.deductions),
        settlement_ref=payload.settlement_ref,
        catch_kg=payload.catch_kg,
        species_label=payload.species_label,
    )
    return _fishing_preview_response(context.company.id, preview)


@router.post(
    "/companies/{company_id}/utvidet/fiskeri/oppgjor/bokfor",
    status_code=status.HTTP_201_CREATED,
    summary="Book fishing settlement voucher (11.11% VAT code 32)",
    openapi_extra=key_post("bokføre fiskerioppgjør med 11,11 % mva"),
)
async def book_fishing_settlement(
    payload: FishingSettlementRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FishingSettlementBookResponse:
    """Post a balanced composite fishing settlement voucher (11.11 % MVA code 32).

    Credits the catch revenue account with SAF-T code ``32`` (11.11 %), credits
    ``2700`` with output VAT, debits levies and crew share (``lagavgift``,
    ``produktavgift``, ``lott``), and debits the bank account for net payout.
    When ``catch_kg`` is provided, automatically records a matching ``kg``
    quantity row linked to the posted voucher and optional ``dimension_value_id``.

    Enforces period locks, open financial years, and VAT registration status.
    Irreversible once posted. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    preview, tx, qty = await fiskeri.book_fishing_settlement(
        db,
        company=context.company,
        settlement_date=payload.settlement_date,
        sales_org_name=payload.sales_org_name,
        gross_catch_ex_vat=payload.gross_catch_ex_vat,
        vat_code=payload.vat_code,
        income_account_number=payload.income_account_number,
        bank_account_number=payload.bank_account_number,
        deductions=_to_deductions(payload.deductions),
        settlement_ref=payload.settlement_ref,
        party_pk=payload.party_id,
        catch_kg=payload.catch_kg,
        species_label=payload.species_label,
        dimension_value_id=payload.dimension_value_id,
        created_by_user_id=user.id,
    )
    base = _fishing_preview_response(context.company.id, preview)
    return FishingSettlementBookResponse(
        **base.model_dump(),
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        quantity_id=qty.id if qty is not None else None,
    )


@router.get(
    "/companies/{company_id}/utvidet/mengder",
    summary="List voucher line farming and production quantities",
    openapi_extra=KEY_READ,
)
async def list_line_quantities(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    dimension_value_id: Annotated[int | None, Query()] = None,
    unit: Annotated[str | None, Query(max_length=16)] = None,
    transaction_pk: Annotated[int | None, Query()] = None,
) -> list[LineQuantityResponse]:
    """List physical quantities (liter, kg, stk, dyr, m3, dekar, timer) linked to vouchers.

    Supports filtering by financial ``year``, ``dimension_value_id`` (e.g. a
    farm driftsgren), ``unit``, and ``transaction_pk``.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await fiskeri.list_line_quantities(
        db,
        company=context.company,
        year=year,
        dimension_value_id=dimension_value_id,
        unit=unit,
        transaction_pk=transaction_pk,
    )
    return [
        LineQuantityResponse(
            company_id=context.company.id,
            id=r.id,
            transaction_pk=r.transaction_pk,
            voucher_no=r.voucher_no,
            transaction_date=r.transaction_date,
            dimension_value_id=r.dimension_value_id,
            dimension_value_code=r.dimension_value_code,
            dimension_value_label=r.dimension_value_label,
            quantity=r.quantity,
            unit=r.unit,
            item_label=r.item_label,
            created_at=as_utc(r.created_at),
        )
        for r in rows
    ]


@router.post(
    "/companies/{company_id}/utvidet/mengder",
    status_code=status.HTTP_201_CREATED,
    summary="Record farming or production quantity on a posted voucher",
    openapi_extra=key_write("registrere mengde og enhet på bilag"),
)
async def create_line_quantity(
    payload: CreateLineQuantityRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> LineQuantityResponse:
    """Attach a physical quantity measurement (e.g. litres of milk, kg of fish, dekar) to a voucher.

    Refusals: 404 ``voucher_not_found`` or ``dimension_not_found`` when the
    referenced voucher or dimension value does not belong to this company;
    422 ``invalid_line_quantity`` for zero quantity, invalid unit, or >3 decimals.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    created = await fiskeri.record_line_quantity(
        db,
        company=context.company,
        transaction_pk=payload.transaction_pk,
        quantity=payload.quantity,
        unit=payload.unit,
        item_label=payload.item_label,
        dimension_value_id=payload.dimension_value_id,
        created_by_user_id=user.id,
    )
    views = await fiskeri.list_line_quantities(
        db, company=context.company, transaction_pk=created.transaction_pk
    )
    match = next(v for v in views if v.id == created.id)
    return LineQuantityResponse(
        company_id=context.company.id,
        id=match.id,
        transaction_pk=match.transaction_pk,
        voucher_no=match.voucher_no,
        transaction_date=match.transaction_date,
        dimension_value_id=match.dimension_value_id,
        dimension_value_code=match.dimension_value_code,
        dimension_value_label=match.dimension_value_label,
        quantity=match.quantity,
        unit=match.unit,
        item_label=match.item_label,
        created_at=as_utc(match.created_at),
    )


@router.get(
    "/companies/{company_id}/utvidet/mengder/sammendrag",
    summary="Summarize recorded quantities by driftsgren and unit",
    openapi_extra=KEY_READ,
)
async def get_line_quantities_summary(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> QuantitySummaryResponse:
    """Aggregate physical farming and fishery quantities by driftsgren, unit, and item label.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await fiskeri.summarize_line_quantities(db, company=context.company, year=year)
    return QuantitySummaryResponse(
        company_id=context.company.id,
        year=year,
        rows=[
            QuantitySummaryRowResponse(
                dimension_value_id=r.dimension_value_id,
                dimension_value_code=r.dimension_value_code,
                dimension_value_label=r.dimension_value_label,
                unit=r.unit,
                item_label=r.item_label,
                total_quantity=r.total_quantity,
                entry_count=r.entry_count,
            )
            for r in rows
        ],
    )
