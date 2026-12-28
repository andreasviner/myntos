"""Stocktaking (varetelling) and stocktake voucher reversal routes."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.api.v1.lager_schemas import (
    ReverseStocktakeRequest,
    ReverseStocktakeResponse,
    StockCountResponse,
    StocktakeLineResponse,
    StocktakeRequest,
    StocktakeResponse,
)
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.lager import service as lager_service

router = APIRouter(tags=["lager"])


@router.post(
    "/companies/{company_id}/lager/varetelling",
    status_code=status.HTTP_201_CREATED,
    summary="Perform stocktaking (varetelling) and optionally post 1460/4300 voucher",
    openapi_extra=key_post("utføre varetelling og bokføre eventuell lagerendring på 1460/4300"),
)
async def run_lager_stocktake(
    payload: StocktakeRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> StocktakeResponse:
    """Perform physical stocktaking (varetelling) for one warehouse.

    Compares each product's physically ``counted_qty`` against book stock,
    records ``telling`` adjustment movements for every non-zero variance, and
    returns ``current_1460_balance``, ``target_1460_balance``, ``ledger_delta``,
    and ``ledger_reconciliation_diff`` (``ledger_delta - total_variance_value_nok``).

    The complete count list is always saved, also when nothing differed
    (``count_id``, read back with ``GET …/lager/varetelling``).

    When ``post_to_ledger=true``, reconciles NS 4102 ``1460 Varelager`` against
    the company's total inventory value as of ``counted_on`` by posting the
    difference between ``1460`` and ``4300 Innkjøp av varer for videresalg``
    in journal ``LAGER`` (when non-zero). If ``ledger_delta`` differs from the
    counted variance ``total_variance_value_nok`` (for example when account 1460
    carries stock outside the stock module), refuses with 409
    ``stocktake_reconciliation_confirmation_required`` unless
    ``confirm_ledger_reconciliation=true`` so a partial count never silently
    writes off the rest of account 1460.

    Enforces financial-year closing and monthly period locks (409
    ``period_locked`` / ``closed_financial_year``) before writing anything when
    ``post_to_ledger=true``. Requires ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await lager_service.perform_stocktake(
        db,
        company=context.company,
        warehouse_id=payload.warehouse_id,
        counted_on=payload.counted_on,
        items=[
            lager_service.StocktakeItemInput(
                product_id=item.product_id,
                counted_qty=item.counted_qty,
                unit_cost_override=item.unit_cost_override,
            )
            for item in payload.items
        ],
        reference=payload.reference,
        post_to_ledger=payload.post_to_ledger,
        confirm_ledger_reconciliation=payload.confirm_ledger_reconciliation,
        created_by_user_id=user.id,
    )
    return StocktakeResponse(
        company_id=result.company_id,
        warehouse_id=result.warehouse_id,
        warehouse_name=result.warehouse_name,
        counted_on=result.counted_on,
        reference=result.reference,
        lines=[
            StocktakeLineResponse(
                product_id=ln.product_id,
                product_number=ln.product_number,
                product_name=ln.product_name,
                unit=ln.unit,
                book_qty=ln.book_qty,
                counted_qty=ln.counted_qty,
                variance_qty=ln.variance_qty,
                unit_cost=ln.unit_cost,
                book_value_nok=ln.book_value_nok,
                counted_value_nok=ln.counted_value_nok,
                variance_value_nok=ln.variance_value_nok,
                movement_id=ln.movement_id,
            )
            for ln in result.lines
        ],
        total_book_value_nok=result.total_book_value_nok,
        total_counted_value_nok=result.total_counted_value_nok,
        total_variance_value_nok=result.total_variance_value_nok,
        current_1460_balance=result.current_1460_balance,
        target_1460_balance=result.target_1460_balance,
        ledger_delta=result.ledger_delta,
        ledger_reconciliation_diff=result.ledger_reconciliation_diff,
        posted_to_ledger=result.posted_to_ledger,
        voucher_id=result.voucher_id,
        voucher_no=result.voucher_no,
        journal_id=result.journal_id,
        count_id=result.count_id,
    )


@router.get(
    "/companies/{company_id}/lager/varetelling",
    summary="List saved stock count lists (varetellingslister)",
    openapi_extra=KEY_READ,
)
async def list_lager_stocktakes(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> list[StockCountResponse]:
    """List the company's saved count lists, newest count first (at most 200).

    Every stocktake keeps its complete list, also when nothing differed: each item
    with quantity, unit, value and how the value was calculated (``valuation``:
    ``vektet_snitt``, ``fifo``, or ``oppgitt`` when a unit cost was entered), and the
    total. This is the documentation of stock that bokføringsforskriften § 6-1
    asks for. Names and values are those of the day of the count.

    ``aar`` limits the list to counts dated in that calendar year. ``reversed`` is
    true when the count's voucher was reversed afterwards. Counts made before
    Myntos kept the lists are not here. Read-only; needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    counts = await lager_service.list_counts(
        db,
        company=context.company,
        first_day=date(aar, 1, 1) if aar is not None else None,
        last_day=date(aar, 12, 31) if aar is not None else None,
    )
    return [
        StockCountResponse.model_validate(asdict(count) | {"created_at": as_utc(count.created_at)})
        for count in counts
    ]


@router.post(
    "/companies/{company_id}/lager/varetelling/{voucher_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    summary="Reverse a posted stocktake (varetelling) voucher and its stock movements",
    openapi_extra=key_post("reversere varetellingsbilag"),
)
async def reverse_lager_stocktake_voucher(
    voucher_id: int,
    payload: ReverseStocktakeRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ReverseStocktakeResponse:
    """Reverse an immutable ``LAGER`` stocktake voucher (varetelling) with a written reason.

    Posts a balanced mirror reversal voucher in journal ``LAGER`` on the
    original stocktake date (storing ``reason`` in ``VoucherExplanation`` per
    bokføringsforskriften § 5-12) and inserts compensating opposite stock
    movements for every ``telling`` movement created by that stocktake so both
    general-ledger account ``1460`` and live stock quantities/valuation unwind
    together.

    Enforces financial-year closing and monthly period locks on the original
    posting date. Refusals: 404 ``voucher_not_found`` (including another
    company's voucher), 409 ``already_reversed``, 409 ``period_locked`` /
    ``closed_financial_year``, 422 ``invalid_lager_data`` (not a stocktake
    voucher or reason shorter than 5 characters). Requires ``ledger:write`` and
    ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await lager_service.reverse_stocktake_voucher(
        db,
        company=context.company,
        voucher_id=voucher_id,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return ReverseStocktakeResponse(
        company_id=result.company_id,
        original_voucher_id=result.original_voucher_id,
        original_voucher_no=result.original_voucher_no,
        reversal_voucher_id=result.reversal_voucher_id,
        reversal_voucher_no=result.reversal_voucher_no,
        journal_id=result.journal_id,
        reversed_on=result.reversed_on,
        reason=result.reason,
        compensating_movement_ids=result.compensating_movement_ids,
    )
