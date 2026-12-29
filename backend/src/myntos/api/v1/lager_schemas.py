"""Pydantic schemas and response mappers for inventory, purchasing, and logistics (lager)."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from myntos.core.clock import as_utc
from myntos.domain.lager.models import (
    PurchaseOrder,
    StockItemSettings,
    StockMovement,
    Warehouse,
)
from myntos.domain.ledger.posting import ZERO, quantize_money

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


ValuationMethodLiteral = Literal["vektet_snitt", "fifo"]
MovementKindLiteral = Literal["mottak", "uttak", "salg", "justering", "telling", "overforing"]
PurchaseOrderStatusActionLiteral = Literal["sendt", "kansellert"]


class WarehouseResponse(BaseModel):
    id: int
    company_id: int
    code: str
    name: str
    address: str | None
    is_default: bool
    active: bool
    created_at: datetime


class CreateWarehouseRequest(_SafeRequestModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=160)
    address: str | None = Field(default=None, max_length=255)
    is_default: bool = False
    active: bool = True


class UpdateWarehouseRequest(_SafeRequestModel):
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


class UpsertStockItemSettingsRequest(_SafeRequestModel):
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


class CreateStockMovementRequest(_SafeRequestModel):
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


class TransferStockRequest(_SafeRequestModel):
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
    incoming_movements: list[StockMovementResponse] = Field(default_factory=list)


class PurchaseOrderLineRequest(_SafeRequestModel):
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


class CreatePurchaseOrderRequest(_SafeRequestModel):
    supplier_id: int
    warehouse_id: int
    order_date: date
    expected_date: date | None = None
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    notes: str | None = Field(default=None, max_length=2000)
    lines: list[PurchaseOrderLineRequest] = Field(min_length=1, max_length=500)


class UpdatePurchaseOrderRequest(_SafeRequestModel):
    supplier_id: int | None = None
    warehouse_id: int | None = None
    order_date: date | None = None
    expected_date: date | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    notes: str | None = Field(default=None, max_length=2000)
    lines: list[PurchaseOrderLineRequest] | None = Field(default=None, max_length=500)


class UpdatePurchaseOrderStatusRequest(_SafeRequestModel):
    status: PurchaseOrderStatusActionLiteral


class GoodsReceiptLineRequest(_SafeRequestModel):
    line_id: int
    receive_qty: Decimal = Field(gt=0)
    unit_cost: Decimal | None = Field(default=None, ge=0)


class ReceivePurchaseOrderRequest(_SafeRequestModel):
    received_on: date
    lines: list[GoodsReceiptLineRequest] = Field(min_length=1, max_length=500)
    reference: str | None = Field(default=None, max_length=120)
    batch_number: str | None = Field(default=None, max_length=64)


class ReceivePurchaseOrderResponse(BaseModel):
    company_id: int
    purchase_order: PurchaseOrderResponse
    movements: list[StockMovementResponse]


class StocktakeItemRequest(_SafeRequestModel):
    product_id: int
    counted_qty: Decimal = Field(ge=0)
    unit_cost_override: Decimal | None = Field(default=None, ge=0)


class StocktakeRequest(_SafeRequestModel):
    warehouse_id: int
    counted_on: date
    items: list[StocktakeItemRequest] = Field(min_length=1, max_length=2000)
    reference: str | None = Field(default=None, max_length=120)
    post_to_ledger: bool = False
    confirm_ledger_reconciliation: bool = False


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
    current_1460_balance: Decimal
    target_1460_balance: Decimal
    ledger_delta: Decimal
    ledger_reconciliation_diff: Decimal
    posted_to_ledger: bool
    voucher_id: int | None
    voucher_no: str | None
    journal_id: str | None
    count_id: int


class StockCountLineResponse(BaseModel):
    product_id: int
    product_number: str
    product_name: str
    unit: str
    book_qty: Decimal
    counted_qty: Decimal
    unit_cost: Decimal
    counted_value_nok: Decimal
    valuation: str


class StockCountResponse(BaseModel):
    id: int
    company_id: int
    warehouse_id: int | None
    warehouse_name: str
    counted_on: date
    reference: str
    counted_by: str | None
    created_at: datetime
    lines: list[StockCountLineResponse]
    book_value_nok: Decimal
    counted_value_nok: Decimal
    voucher_id: int | None
    voucher_no: str | None
    reversed: bool


class ReverseStocktakeRequest(_SafeRequestModel):
    reason: str = Field(min_length=5, max_length=4000)


class ReverseStocktakeResponse(BaseModel):
    company_id: int
    original_voucher_id: int
    original_voucher_no: str
    reversal_voucher_id: int
    reversal_voucher_no: str
    journal_id: str
    reversed_on: date
    reason: str
    compensating_movement_ids: list[int]


def warehouse_response(wh: Warehouse) -> WarehouseResponse:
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


def settings_response(item: StockItemSettings) -> StockItemSettingsResponse:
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


def movement_response(mov: StockMovement) -> StockMovementResponse:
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


def po_response(po: PurchaseOrder) -> PurchaseOrderResponse:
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
