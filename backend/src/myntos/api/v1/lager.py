"""Inventory, purchasing, and logistics (lager og logistikk) API endpoints.

Strictly company-scoped through :data:`CurrentCompany`. Supports multi-warehouse
management, live stock balances and valuation (weighted average and FIFO per
regnskapsloven § 5-5), reorder-point alerts, purchase orders with goods receipt
(varemottak) and Norwegian A4 PDFs (Innkjøpsordre and Plukkliste), stock
transfers, and stocktaking (varetelling) with optional balanced 1460/4300
inventory-change ledger posting.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_write,
)
from myntos.core.clock import as_utc
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.lager import service as lager_service
from myntos.domain.lager.models import (
    PurchaseOrder,
    StockItemSettings,
    StockMovement,
    Warehouse,
)
from myntos.domain.ledger.posting import ZERO, quantize_money

router = APIRouter(tags=["lager"])

ValuationMethodLiteral = Literal["vektet_snitt", "fifo"]
MovementKindLiteral = Literal["mottak", "uttak", "salg", "justering", "telling", "overforing"]
PurchaseOrderStatusActionLiteral = Literal["sendt", "kansellert"]


# --- Schemas -------------------------------------------------------------------------


class WarehouseResponse(BaseModel):
    id: int
    company_id: int
    code: str
    name: str
    address: str | None
    is_default: bool
    active: bool
    created_at: datetime


class CreateWarehouseRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=160)
    address: str | None = Field(default=None, max_length=255)
    is_default: bool = False
    active: bool = True


class UpdateWarehouseRequest(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    address: str | None = Field(default=None, max_length=255)
    is_default: bool | None = None
    active: bool | None = None


class StockItemSettingsResponse(BaseModel):
    id: int
    company_id: int
    product_id: int
    product_number: str
    product_name: str
    track_stock: bool
    valuation_method: str
    reorder_point: Decimal
    barcode: str | None
    sku_location: str | None
    updated_at: datetime


class UpsertStockItemSettingsRequest(BaseModel):
    track_stock: bool = True
    valuation_method: ValuationMethodLiteral = "vektet_snitt"
    reorder_point: Decimal = Field(default=Decimal("0.000"), ge=0)
    barcode: str | None = Field(default=None, max_length=64)
    sku_location: str | None = Field(default=None, max_length=64)


class StockLevelResponse(BaseModel):
    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    product_id: int
    product_number: str
    product_name: str
    unit: str
    track_stock: bool
    valuation_method: str
    on_hand_qty: Decimal
    reorder_point: Decimal
    below_reorder: bool
    unit_cost: Decimal
    inventory_value_nok: Decimal
    barcode: str | None
    sku_location: str | None
    last_moved_on: date | None


class StockOverviewResponse(BaseModel):
    company_id: int
    warehouse_count: int
    tracked_sku_count: int
    low_stock_count: int
    total_inventory_value_nok: Decimal
    rows: list[StockLevelResponse]


class StockMovementResponse(BaseModel):
    id: int
    company_id: int
    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    product_id: int
    product_number: str
    product_name: str
    movement_kind: str
    quantity_delta: Decimal
    unit_cost: Decimal
    reference: str | None
    purchase_order_id: int | None
    sales_document_id: int | None
    batch_number: str | None
    moved_on: date
    created_by_user_id: int | None
    created_at: datetime


class CreateStockMovementRequest(BaseModel):
    warehouse_id: int
    product_id: int
    movement_kind: MovementKindLiteral
    quantity_delta: Decimal
    unit_cost: Decimal = Field(default=Decimal("0.00"), ge=0)
    moved_on: date
    reference: str | None = Field(default=None, max_length=120)
    purchase_order_id: int | None = None
    sales_document_id: int | None = None
    batch_number: str | None = Field(default=None, max_length=64)


class TransferStockRequest(BaseModel):
    from_warehouse_id: int
    to_warehouse_id: int
    product_id: int
    quantity: Decimal = Field(gt=0)
    moved_on: date
    reference: str | None = Field(default=None, max_length=120)
    batch_number: str | None = Field(default=None, max_length=64)


class TransferStockResponse(BaseModel):
    company_id: int
    outgoing: StockMovementResponse
    incoming: StockMovementResponse


class PurchaseOrderLineRequest(BaseModel):
    product_id: int | None = None
    description: str = Field(min_length=1, max_length=500)
    ordered_qty: Decimal = Field(gt=0)
    unit_price: Decimal = Field(ge=0)
    tax_code: str = Field(default="1", min_length=1, max_length=16)


class PurchaseOrderLineResponse(BaseModel):
    id: int
    line_no: int
    product_id: int | None
    product_number: str | None
    description: str
    ordered_qty: Decimal
    received_qty: Decimal
    remaining_qty: Decimal
    unit_price: Decimal
    tax_code: str
    line_total: Decimal


class PurchaseOrderResponse(BaseModel):
    id: int
    company_id: int
    po_number: int
    supplier_id: int
    supplier_name: str
    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    status: str
    order_date: date
    expected_date: date | None
    currency: str
    notes: str | None
    net_total: Decimal
    created_by_user_id: int | None
    created_at: datetime
    lines: list[PurchaseOrderLineResponse]


class CreatePurchaseOrderRequest(BaseModel):
    supplier_id: int
    warehouse_id: int
    order_date: date
    expected_date: date | None = None
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    notes: str | None = Field(default=None, max_length=2000)
    lines: list[PurchaseOrderLineRequest] = Field(min_length=1)


class UpdatePurchaseOrderRequest(BaseModel):
    supplier_id: int | None = None
    warehouse_id: int | None = None
    order_date: date | None = None
    expected_date: date | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    notes: str | None = Field(default=None, max_length=2000)
    lines: list[PurchaseOrderLineRequest] | None = None


class UpdatePurchaseOrderStatusRequest(BaseModel):
    status: PurchaseOrderStatusActionLiteral


class GoodsReceiptLineRequest(BaseModel):
    line_id: int
    receive_qty: Decimal = Field(gt=0)
    unit_cost: Decimal | None = Field(default=None, ge=0)


class ReceivePurchaseOrderRequest(BaseModel):
    received_on: date
    lines: list[GoodsReceiptLineRequest] = Field(min_length=1)
    reference: str | None = Field(default=None, max_length=120)
    batch_number: str | None = Field(default=None, max_length=64)


class ReceivePurchaseOrderResponse(BaseModel):
    company_id: int
    purchase_order: PurchaseOrderResponse
    movements: list[StockMovementResponse]


class StocktakeItemRequest(BaseModel):
    product_id: int
    counted_qty: Decimal = Field(ge=0)
    unit_cost_override: Decimal | None = Field(default=None, ge=0)


class StocktakeRequest(BaseModel):
    warehouse_id: int
    counted_on: date
    items: list[StocktakeItemRequest] = Field(min_length=1)
    reference: str | None = Field(default=None, max_length=120)
    post_to_ledger: bool = False


class StocktakeLineResponse(BaseModel):
    product_id: int
    product_number: str
    product_name: str
    unit: str
    book_qty: Decimal
    counted_qty: Decimal
    variance_qty: Decimal
    unit_cost: Decimal
    book_value_nok: Decimal
    counted_value_nok: Decimal
    variance_value_nok: Decimal
    movement_id: int | None


class StocktakeResponse(BaseModel):
    company_id: int
    warehouse_id: int
    warehouse_name: str
    counted_on: date
    reference: str
    lines: list[StocktakeLineResponse]
    total_book_value_nok: Decimal
    total_counted_value_nok: Decimal
    total_variance_value_nok: Decimal
    posted_to_ledger: bool
    voucher_id: int | None
    voucher_no: str | None
    journal_id: str | None


# --- Response mappers ----------------------------------------------------------------


def _warehouse_response(wh: Warehouse) -> WarehouseResponse:
    return WarehouseResponse(
        id=wh.id,
        company_id=wh.company_id,
        code=wh.code,
        name=wh.name,
        address=wh.address,
        is_default=wh.is_default,
        active=wh.active,
        created_at=as_utc(wh.created_at),
    )


def _settings_response(item: StockItemSettings) -> StockItemSettingsResponse:
    return StockItemSettingsResponse(
        id=item.id,
        company_id=item.company_id,
        product_id=item.product_id,
        product_number=item.product.product_number,
        product_name=item.product.name,
        track_stock=item.track_stock,
        valuation_method=item.valuation_method,
        reorder_point=item.reorder_point,
        barcode=item.barcode,
        sku_location=item.sku_location,
        updated_at=as_utc(item.updated_at),
    )


def _movement_response(mov: StockMovement) -> StockMovementResponse:
    return StockMovementResponse(
        id=mov.id,
        company_id=mov.company_id,
        warehouse_id=mov.warehouse_id,
        warehouse_code=mov.warehouse.code,
        warehouse_name=mov.warehouse.name,
        product_id=mov.product_id,
        product_number=mov.product.product_number,
        product_name=mov.product.name,
        movement_kind=mov.movement_kind,
        quantity_delta=mov.quantity_delta,
        unit_cost=mov.unit_cost,
        reference=mov.reference,
        purchase_order_id=mov.purchase_order_id,
        sales_document_id=mov.sales_document_id,
        batch_number=mov.batch_number,
        moved_on=mov.moved_on,
        created_by_user_id=mov.created_by_user_id,
        created_at=as_utc(mov.created_at),
    )


def _po_response(po: PurchaseOrder) -> PurchaseOrderResponse:
    line_responses: list[PurchaseOrderLineResponse] = []
    net_total = ZERO
    for ln in po.lines:
        line_total = quantize_money(ln.ordered_qty * ln.unit_price)
        net_total = quantize_money(net_total + line_total)
        remaining = max(Decimal("0.000"), ln.ordered_qty - ln.received_qty)
        line_responses.append(
            PurchaseOrderLineResponse(
                id=ln.id,
                line_no=ln.line_no,
                product_id=ln.product_id,
                product_number=ln.product.product_number if ln.product else None,
                description=ln.description,
                ordered_qty=ln.ordered_qty,
                received_qty=ln.received_qty,
                remaining_qty=remaining,
                unit_price=ln.unit_price,
                tax_code=ln.tax_code,
                line_total=line_total,
            )
        )
    return PurchaseOrderResponse(
        id=po.id,
        company_id=po.company_id,
        po_number=po.po_number,
        supplier_id=po.supplier_id,
        supplier_name=po.supplier.name,
        warehouse_id=po.warehouse_id,
        warehouse_code=po.warehouse.code,
        warehouse_name=po.warehouse.name,
        status=po.status,
        order_date=po.order_date,
        expected_date=po.expected_date,
        currency=po.currency,
        notes=po.notes,
        net_total=net_total,
        created_by_user_id=po.created_by_user_id,
        created_at=as_utc(po.created_at),
        lines=line_responses,
    )


# --- Routes: Stock Overview & Warehouses ---------------------------------------------


@router.get(
    "/companies/{company_id}/lager/oversikt",
    summary="Live stock balances, 1460 inventory valuation, and low-stock alerts",
    openapi_extra=KEY_READ,
)
async def get_lager_oversikt(
    context: CurrentCompany,
    db: DbSession,
    warehouse_id: Annotated[int | None, Query()] = None,
    low_stock_only: Annotated[bool, Query()] = False,
) -> StockOverviewResponse:
    """Compute live stock levels, NOK valuation (1460 Varelager), and low-stock alerts.

    Quantities and cost values are derived directly from immutable stock
    movements using each product's configured valuation method
    (``vektet_snitt`` or ``fifo`` per regnskapsloven § 5-5). Pass
    ``warehouse_id`` to scope to one warehouse or ``low_stock_only=true`` to
    return only items at or below their ``reorder_point``.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    overview = await lager_service.get_stock_overview(
        db,
        company=context.company,
        warehouse_id=warehouse_id,
        low_stock_only=low_stock_only,
    )
    return StockOverviewResponse(
        company_id=overview.company_id,
        warehouse_count=overview.warehouse_count,
        tracked_sku_count=overview.tracked_sku_count,
        low_stock_count=overview.low_stock_count,
        total_inventory_value_nok=overview.total_inventory_value_nok,
        rows=[
            StockLevelResponse(
                warehouse_id=r.warehouse_id,
                warehouse_code=r.warehouse_code,
                warehouse_name=r.warehouse_name,
                product_id=r.product_id,
                product_number=r.product_number,
                product_name=r.product_name,
                unit=r.unit,
                track_stock=r.track_stock,
                valuation_method=r.valuation_method,
                on_hand_qty=r.on_hand_qty,
                reorder_point=r.reorder_point,
                below_reorder=r.below_reorder,
                unit_cost=r.unit_cost,
                inventory_value_nok=r.inventory_value_nok,
                barcode=r.barcode,
                sku_location=r.sku_location,
                last_moved_on=r.last_moved_on,
            )
            for r in overview.rows
        ],
    )


@router.get(
    "/companies/{company_id}/lager/lagre",
    summary="List company warehouses",
    openapi_extra=KEY_READ,
)
async def list_lager_warehouses(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> list[WarehouseResponse]:
    """List physical or virtual warehouses (lagersteder) configured for the company.

    Ordered default warehouse first, then active warehouses by ``code``.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await lager_service.list_warehouses(
        db, company=context.company, active_only=active_only
    )
    return [_warehouse_response(item) for item in items]


@router.post(
    "/companies/{company_id}/lager/lagre",
    status_code=status.HTTP_201_CREATED,
    summary="Create a warehouse",
    openapi_extra=key_write("opprette et lagersted"),
)
async def create_lager_warehouse(
    payload: CreateWarehouseRequest,
    context: CurrentCompany,
    db: DbSession,
) -> WarehouseResponse:
    """Create a new warehouse (lagersted) for the company.

    The first warehouse created for a company is automatically marked
    ``is_default=true``. Setting ``is_default=true`` clears the default flag on
    other warehouses in the same company. Codes are normalised to uppercase and
    unique per company (409 ``duplicate_warehouse`` on collision).

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    wh = await lager_service.create_warehouse(
        db,
        company=context.company,
        code=payload.code,
        name=payload.name,
        address=payload.address,
        is_default=payload.is_default,
        active=payload.active,
    )
    return _warehouse_response(wh)


@router.patch(
    "/companies/{company_id}/lager/lagre/{warehouse_id}",
    summary="Update a warehouse",
    openapi_extra=key_write("oppdatere et lagersted"),
)
async def update_lager_warehouse(
    warehouse_id: int,
    payload: UpdateWarehouseRequest,
    context: CurrentCompany,
    db: DbSession,
) -> WarehouseResponse:
    """Update a warehouse's code, name, address, default flag, or active status.

    Returns 404 ``warehouse_not_found`` if the warehouse belongs to another
    company or does not exist. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    wh = await lager_service.update_warehouse(
        db,
        company=context.company,
        warehouse_id=warehouse_id,
        code=payload.code if "code" in fields and payload.code is not None else lager_service.UNSET,
        name=payload.name if "name" in fields and payload.name is not None else lager_service.UNSET,
        address=payload.address if "address" in fields else lager_service.UNSET,
        is_default=payload.is_default
        if "is_default" in fields and payload.is_default is not None
        else lager_service.UNSET,
        active=payload.active
        if "active" in fields and payload.active is not None
        else lager_service.UNSET,
    )
    return _warehouse_response(wh)


@router.delete(
    "/companies/{company_id}/lager/lagre/{warehouse_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an unused warehouse",
    openapi_extra=key_write("slette et lagersted"),
)
async def delete_lager_warehouse(
    warehouse_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete an unused warehouse.

    Refuses with 409 ``warehouse_in_use`` if any stock movement or purchase
    order references this warehouse; deactivate it via PATCH instead.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await lager_service.delete_warehouse(db, company=context.company, warehouse_id=warehouse_id)


# --- Routes: Item Settings -----------------------------------------------------------


@router.get(
    "/companies/{company_id}/lager/innstillinger",
    summary="List stock item settings",
    openapi_extra=KEY_READ,
)
async def list_lager_item_settings(
    context: CurrentCompany,
    db: DbSession,
) -> list[StockItemSettingsResponse]:
    """List per-product stock control settings (valuation, reorder point, barcode, location).

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await lager_service.list_item_settings(db, company=context.company)
    return [_settings_response(item) for item in items]


@router.put(
    "/companies/{company_id}/lager/innstillinger/{product_id}",
    summary="Upsert stock settings for a product",
    openapi_extra=key_write("oppdatere lagerinnstillinger for et produkt"),
)
async def upsert_lager_item_settings(
    product_id: int,
    payload: UpsertStockItemSettingsRequest,
    context: CurrentCompany,
    db: DbSession,
) -> StockItemSettingsResponse:
    """Create or update stock control settings for a registered product.

    Controls whether stock is tracked (``track_stock``), Norwegian valuation
    method (``vektet_snitt`` or ``fifo``), low-stock ``reorder_point``,
    ``barcode``, and shelf ``sku_location``. Returns 404 ``product_not_found``
    when the product is not in this company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    saved = await lager_service.upsert_item_settings(
        db,
        company=context.company,
        product_id=product_id,
        track_stock=payload.track_stock,
        valuation_method=payload.valuation_method,
        reorder_point=payload.reorder_point,
        barcode=payload.barcode,
        sku_location=payload.sku_location,
    )
    return _settings_response(saved)


# --- Routes: Movements, Transfers, Stocktake & Pick List -----------------------------


@router.get(
    "/companies/{company_id}/lager/bevegelser",
    summary="List stock movements",
    openapi_extra=KEY_READ,
)
async def list_lager_movements(
    context: CurrentCompany,
    db: DbSession,
    warehouse_id: Annotated[int | None, Query()] = None,
    product_id: Annotated[int | None, Query()] = None,
    movement_kind: Annotated[MovementKindLiteral | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[StockMovementResponse]:
    """List stock movements ordered newest first.

    Optionally filter by ``warehouse_id``, ``product_id``, or ``movement_kind``
    (``mottak``, ``uttak``, ``salg``, ``justering``, ``telling``, ``overforing``).
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await lager_service.list_movements(
        db,
        company=context.company,
        warehouse_id=warehouse_id,
        product_id=product_id,
        movement_kind=movement_kind,
        limit=limit,
    )
    return [_movement_response(item) for item in items]


@router.post(
    "/companies/{company_id}/lager/bevegelser",
    status_code=status.HTTP_201_CREATED,
    summary="Record a stock movement",
    openapi_extra=key_write("registrere en lagerbevegelse"),
)
async def create_lager_movement(
    payload: CreateStockMovementRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> StockMovementResponse:
    """Record an immutable stock movement (mottak, uttak, salg, justering, telling).

    ``mottak`` requires a positive ``quantity_delta``; ``uttak`` and ``salg``
    require a negative ``quantity_delta``. ``justering`` accepts positive or
    negative adjustments. Posts nothing to the general ledger; use
    ``POST …/lager/varetelling`` for ledger-backed inventory count postings.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    mov = await lager_service.record_movement(
        db,
        company=context.company,
        warehouse_id=payload.warehouse_id,
        product_id=payload.product_id,
        movement_kind=payload.movement_kind,
        quantity_delta=payload.quantity_delta,
        unit_cost=payload.unit_cost,
        moved_on=payload.moved_on,
        reference=payload.reference,
        purchase_order_id=payload.purchase_order_id,
        sales_document_id=payload.sales_document_id,
        batch_number=payload.batch_number,
        created_by_user_id=user.id,
    )
    return _movement_response(mov)


@router.post(
    "/companies/{company_id}/lager/overforing",
    status_code=status.HTTP_201_CREATED,
    summary="Transfer stock between warehouses",
    openapi_extra=key_write("overføre varer mellom lagersteder"),
)
async def create_lager_transfer(
    payload: TransferStockRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> TransferStockResponse:
    """Transfer a positive quantity of a product from one warehouse to another.

    Atomically creates a paired negative ``overforing`` movement out of
    ``from_warehouse_id`` and a positive ``overforing`` movement into
    ``to_warehouse_id`` valued at the source warehouse's current unit cost.
    Refuses with 409 ``insufficient_stock`` if the source warehouse holds less
    than ``quantity``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    out_mov, in_mov = await lager_service.transfer_stock(
        db,
        company=context.company,
        from_warehouse_id=payload.from_warehouse_id,
        to_warehouse_id=payload.to_warehouse_id,
        product_id=payload.product_id,
        quantity=payload.quantity,
        moved_on=payload.moved_on,
        reference=payload.reference,
        batch_number=payload.batch_number,
        created_by_user_id=user.id,
    )
    return TransferStockResponse(
        company_id=context.company.id,
        outgoing=_movement_response(out_mov),
        incoming=_movement_response(in_mov),
    )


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
    when ``post_to_ledger=true`` and the net NOK variance is non-zero, posts a
    balanced VAT-free voucher between NS 4102 ``1460 Varelager`` and ``4300
    Innkjøp av varer for videresalg`` in journal ``LAGER``.

    Enforces financial-year closing and monthly period locks (409
    ``period_locked`` / ``closed_financial_year``) before writing anything when
    ``post_to_ledger=true``. Requires ``ledger:write``.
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
        posted_to_ledger=result.posted_to_ledger,
        voucher_id=result.voucher_id,
        voucher_no=result.voucher_no,
        journal_id=result.journal_id,
    )


@router.get(
    "/companies/{company_id}/lager/lagre/{warehouse_id}/plukkliste/pdf",
    summary="Download Norwegian A4 Plukkliste PDF for a warehouse",
    openapi_extra=KEY_READ,
)
async def download_lager_pick_list_pdf(
    warehouse_id: int,
    context: CurrentCompany,
    db: DbSession,
    reference: Annotated[str | None, Query(max_length=120)] = None,
) -> Response:
    """Generate and download a Norwegian A4 Plukkliste PDF for a warehouse.

    Lists all in-stock items sorted by shelf location (``sku_location``) and
    product number, including barcode, on-hand quantity, pick column, and
    picker sign-off footer. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await lager_service.build_pick_list_pdf(
        db,
        company=context.company,
        warehouse_id=warehouse_id,
        reference=reference,
    )
    from myntos.api.files import file_response

    return file_response(pdf_bytes, media_type=PDF_CONTENT_TYPE, filename=filename)


# --- Routes: Purchase Orders (Innkjøpsordre) & Goods Receipt -------------------------


@router.get(
    "/companies/{company_id}/lager/innkjopsordrer",
    summary="List purchase orders",
    openapi_extra=KEY_READ,
)
async def list_lager_purchase_orders(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[
        Literal["utkast", "sendt", "delvis_mottatt", "mottatt", "kansellert"] | None,
        Query(alias="status"),
    ] = None,
    supplier_id: Annotated[int | None, Query()] = None,
) -> list[PurchaseOrderResponse]:
    """List purchase orders (innkjøpsordrer) ordered newest PO number first.

    Optionally filter by ``status`` or ``supplier_id``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    orders = await lager_service.list_purchase_orders(
        db,
        company=context.company,
        status_filter=status_filter,
        supplier_id=supplier_id,
    )
    return [_po_response(po) for po in orders]


@router.post(
    "/companies/{company_id}/lager/innkjopsordrer",
    status_code=status.HTTP_201_CREATED,
    summary="Create a purchase order",
    openapi_extra=key_write("opprette en innkjøpsordre"),
)
async def create_lager_purchase_order(
    payload: CreatePurchaseOrderRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PurchaseOrderResponse:
    """Create a draft purchase order (innkjøpsordre) to a registered supplier.

    Assigns the next sequential per-company ``po_number``. Commercial document
    only: posts nothing to the general ledger. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    po = await lager_service.create_purchase_order(
        db,
        company=context.company,
        supplier_id=payload.supplier_id,
        warehouse_id=payload.warehouse_id,
        order_date=payload.order_date,
        expected_date=payload.expected_date,
        currency=payload.currency,
        notes=payload.notes,
        lines=[
            lager_service.PurchaseOrderLineInput(
                product_id=ln.product_id,
                description=ln.description,
                ordered_qty=ln.ordered_qty,
                unit_price=ln.unit_price,
                tax_code=ln.tax_code,
            )
            for ln in payload.lines
        ],
        created_by_user_id=user.id,
    )
    return _po_response(po)


@router.get(
    "/companies/{company_id}/lager/innkjopsordrer/{po_id}",
    summary="Get one purchase order",
    openapi_extra=KEY_READ,
)
async def get_lager_purchase_order(
    po_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> PurchaseOrderResponse:
    """Fetch a single purchase order with its lines and received quantities.

    Returns 404 ``purchase_order_not_found`` if missing or belonging to another
    company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    po = await lager_service.get_purchase_order(db, company=context.company, po_id=po_id)
    return _po_response(po)


@router.patch(
    "/companies/{company_id}/lager/innkjopsordrer/{po_id}",
    summary="Update a draft purchase order",
    openapi_extra=key_write("oppdatere en innkjøpsordre"),
)
async def update_lager_purchase_order(
    po_id: int,
    payload: UpdatePurchaseOrderRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PurchaseOrderResponse:
    """Update a purchase order while it is in status ``utkast``.

    Refuses once sent, received, or cancelled (409 ``purchase_order_state``).
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    po = await lager_service.update_purchase_order(
        db,
        company=context.company,
        po_id=po_id,
        supplier_id=payload.supplier_id
        if "supplier_id" in fields and payload.supplier_id is not None
        else lager_service.UNSET,
        warehouse_id=payload.warehouse_id
        if "warehouse_id" in fields and payload.warehouse_id is not None
        else lager_service.UNSET,
        order_date=payload.order_date
        if "order_date" in fields and payload.order_date is not None
        else lager_service.UNSET,
        expected_date=payload.expected_date if "expected_date" in fields else lager_service.UNSET,
        currency=payload.currency
        if "currency" in fields and payload.currency is not None
        else lager_service.UNSET,
        notes=payload.notes if "notes" in fields else lager_service.UNSET,
        lines=(
            [
                lager_service.PurchaseOrderLineInput(
                    product_id=ln.product_id,
                    description=ln.description,
                    ordered_qty=ln.ordered_qty,
                    unit_price=ln.unit_price,
                    tax_code=ln.tax_code,
                )
                for ln in payload.lines
            ]
            if "lines" in fields and payload.lines is not None
            else lager_service.UNSET
        ),
    )
    return _po_response(po)


@router.post(
    "/companies/{company_id}/lager/innkjopsordrer/{po_id}/status",
    summary="Update purchase order status",
    openapi_extra=key_write("endre status på en innkjøpsordre"),
)
async def update_lager_purchase_order_status(
    po_id: int,
    payload: UpdatePurchaseOrderStatusRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PurchaseOrderResponse:
    """Mark a draft purchase order ``sendt`` or cancel an open order (``kansellert``).

    Goods receipts automatically transition status to ``delvis_mottatt`` or
    ``mottatt`` through ``POST …/lager/innkjopsordrer/{po_id}/mottak``.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    po = await lager_service.update_purchase_order_status(
        db, company=context.company, po_id=po_id, new_status=payload.status
    )
    return _po_response(po)


@router.post(
    "/companies/{company_id}/lager/innkjopsordrer/{po_id}/mottak",
    status_code=status.HTTP_201_CREATED,
    summary="Record goods receipt (varemottak) on a purchase order",
    openapi_extra=key_write("registrere varemottak på en innkjøpsordre"),
)
async def receive_lager_purchase_order(
    po_id: int,
    payload: ReceivePurchaseOrderRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ReceivePurchaseOrderResponse:
    """Record partial or full goods receipt (varemottak) against a purchase order.

    Increments ``received_qty`` on each received line, records matching
    ``mottak`` stock movements into the order's warehouse (for lines linked to a
    product), and advances the PO status to ``delvis_mottatt`` or ``mottatt``.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    po, movements = await lager_service.receive_purchase_order(
        db,
        company=context.company,
        po_id=po_id,
        received_on=payload.received_on,
        lines=[
            lager_service.GoodsReceiptLineInput(
                line_id=ln.line_id,
                receive_qty=ln.receive_qty,
                unit_cost=ln.unit_cost,
            )
            for ln in payload.lines
        ],
        reference=payload.reference,
        batch_number=payload.batch_number,
        created_by_user_id=user.id,
    )
    return ReceivePurchaseOrderResponse(
        company_id=context.company.id,
        purchase_order=_po_response(po),
        movements=[_movement_response(mov) for mov in movements],
    )


@router.get(
    "/companies/{company_id}/lager/innkjopsordrer/{po_id}/pdf",
    summary="Download Norwegian A4 Innkjøpsordre PDF",
    openapi_extra=KEY_READ,
)
async def download_lager_purchase_order_pdf(
    po_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Generate and download an A4 Norwegian Innkjøpsordre PDF for the purchase order.

    Includes buyer and supplier details, delivery warehouse address, line items,
    ordered vs. received quantities, and net total. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await lager_service.build_purchase_order_pdf(
        db, company=context.company, po_id=po_id
    )
    from myntos.api.files import file_response

    return file_response(pdf_bytes, media_type=PDF_CONTENT_TYPE, filename=filename)
