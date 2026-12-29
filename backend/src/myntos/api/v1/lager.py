"""Inventory, purchasing, and logistics (lager og logistikk) API endpoints.

Strictly company-scoped through :data:`CurrentCompany`. Supports multi-warehouse
management, live stock balances and valuation (weighted average and FIFO per
regnskapsloven § 5-5), reorder-point alerts, purchase orders with goods receipt
(varemottak) and Norwegian A4 PDFs (Innkjøpsordre and Plukkliste), stock
transfers, and stocktaking (varetelling) with optional balanced 1460/4300
inventory-change ledger posting.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.api.v1.lager_schemas import (
    _CTRL_CHARS_RE,
    _MAX_PG_INT32,
    CreatePurchaseOrderRequest,
    CreateStockMovementRequest,
    CreateWarehouseRequest,
    GoodsReceiptLineRequest,
    MovementKindLiteral,
    PurchaseOrderLineRequest,
    PurchaseOrderLineResponse,
    PurchaseOrderResponse,
    PurchaseOrderStatusActionLiteral,
    ReceivePurchaseOrderRequest,
    ReceivePurchaseOrderResponse,
    ReverseStocktakeRequest,
    ReverseStocktakeResponse,
    StockItemSettingsResponse,
    StockLevelResponse,
    StockMovementResponse,
    StockOverviewResponse,
    StocktakeItemRequest,
    StocktakeLineResponse,
    StocktakeRequest,
    StocktakeResponse,
    TransferStockRequest,
    TransferStockResponse,
    UpdatePurchaseOrderRequest,
    UpdatePurchaseOrderStatusRequest,
    UpdateWarehouseRequest,
    UpsertStockItemSettingsRequest,
    ValuationMethodLiteral,
    WarehouseResponse,
)
from myntos.api.v1.lager_schemas import (
    movement_response as _movement_response,
)
from myntos.api.v1.lager_schemas import (
    po_response as _po_response,
)
from myntos.api.v1.lager_schemas import (
    settings_response as _settings_response,
)
from myntos.api.v1.lager_schemas import (
    warehouse_response as _warehouse_response,
)
from myntos.api.v1.lager_stocktake import router as _stocktake_router
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.lager import service as lager_service
from myntos.domain.lager.errors import InvalidLagerDataError

router = APIRouter(tags=["lager"])
router.include_router(_stocktake_router)

__all__ = [
    "CreatePurchaseOrderRequest",
    "CreateStockMovementRequest",
    "CreateWarehouseRequest",
    "GoodsReceiptLineRequest",
    "MovementKindLiteral",
    "PurchaseOrderLineRequest",
    "PurchaseOrderLineResponse",
    "PurchaseOrderResponse",
    "PurchaseOrderStatusActionLiteral",
    "ReceivePurchaseOrderRequest",
    "ReceivePurchaseOrderResponse",
    "ReverseStocktakeRequest",
    "ReverseStocktakeResponse",
    "StockItemSettingsResponse",
    "StockLevelResponse",
    "StockMovementResponse",
    "StockOverviewResponse",
    "StocktakeItemRequest",
    "StocktakeLineResponse",
    "StocktakeRequest",
    "StocktakeResponse",
    "TransferStockRequest",
    "TransferStockResponse",
    "UpdatePurchaseOrderRequest",
    "UpdatePurchaseOrderStatusRequest",
    "UpdateWarehouseRequest",
    "UpsertStockItemSettingsRequest",
    "ValuationMethodLiteral",
    "WarehouseResponse",
    "router",
]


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
    warehouse_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
    product_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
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

    Atomically creates a negative ``overforing`` movement out of
    ``from_warehouse_id`` and one or more positive ``overforing`` movements
    into ``to_warehouse_id`` (preserving exact FIFO cost layers in
    ``incoming_movements`` while returning a backwards-compatible summary in
    ``incoming``). Refuses with 409 ``insufficient_stock`` if the source
    warehouse holds less than ``quantity``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    out_mov, in_movs = await lager_service.transfer_stock(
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
    incoming_responses = [_movement_response(mov) for mov in in_movs]
    incoming_summary = (
        incoming_responses[0]
        if len(incoming_responses) == 1
        else incoming_responses[0].model_copy(
            update={
                "quantity_delta": sum((mov.quantity_delta for mov in in_movs), Decimal("0.000")),
                "unit_cost": out_mov.unit_cost,
            }
        )
    )
    return TransferStockResponse(
        company_id=context.company.id,
        outgoing=_movement_response(out_mov),
        incoming=incoming_summary,
        incoming_movements=incoming_responses,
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
    if reference is not None and _CTRL_CHARS_RE.search(reference):
        raise InvalidLagerDataError("feltet inneholder ugyldige tegn")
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
    supplier_id: Annotated[int | None, Query(ge=1, le=_MAX_PG_INT32)] = None,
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
