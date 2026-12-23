"""Domain service for inventory, purchasing, and logistics (lager og logistikk).

Nothing here commits; the HTTP request owns the database transaction so
warehouses, goods receipts, movements, and stocktaking vouchers persist
atomically.

**Accounting rules:**

- Live stock quantities per ``(warehouse, product)`` are strictly derived from
  :class:`StockMovement` rows, never stored as a drift-prone balance column.
- Inventory valuation supports both **weighted average** (``vektet_snitt``)
  and **FIFO** (``fifo``) per regnskapsloven § 5-5, computing exact ``Decimal``
  balances corresponding to NS 4102 ``1460 Varelager``.
- Stocktaking (``varetelling``) computes variance against book stock, records
  ``telling`` stock movements for every non-zero quantity difference, and
  optionally posts a balanced VAT-free voucher between ``1460 Varelager`` and
  ``4300 Innkjøp av varer for videresalg`` in the ``LAGER`` journal after
  enforcing financial year and monthly period locks via
  :func:`myntos.domain.ledger.service.ensure_financial_year`.
"""

from __future__ import annotations

from myntos.domain.lager.service.movements import list_movements, record_movement, transfer_stock
from myntos.domain.lager.service.pdfs import (
    _format_address,
    build_pick_list_pdf,
    build_purchase_order_pdf,
)
from myntos.domain.lager.service.purchase_orders import (
    _build_po_lines,
    _next_po_number,
    create_purchase_order,
    get_purchase_order,
    list_purchase_orders,
    receive_purchase_order,
    update_purchase_order,
    update_purchase_order_status,
)
from myntos.domain.lager.service.stocktake import (
    perform_stocktake,
    reverse_stocktake_voucher,
)
from myntos.domain.lager.service.types import (
    INVENTORY_ASSET_ACCOUNT,
    INVENTORY_ASSET_DESCRIPTION,
    INVENTORY_CHANGE_ACCOUNT,
    INVENTORY_CHANGE_DESCRIPTION,
    LAGER_JOURNAL_DESCRIPTION,
    LAGER_JOURNAL_ID,
    LAGER_JOURNAL_TYPE,
    QTY_STEP,
    QTY_ZERO,
    STOCKTAKE_VOUCHER_TYPE,
    UNSET,
    GoodsReceiptLineInput,
    PurchaseOrderLineInput,
    StockLevelRow,
    StockOverview,
    StocktakeItemInput,
    StocktakeLineResult,
    StocktakeResult,
    StocktakeReversalResult,
    ValuationResult,
    _check_money,
    _check_qty,
    _clean_text,
    _UnsetType,
)
from myntos.domain.lager.service.valuation import (
    compute_stock_valuation,
    get_stock_overview,
    valuation_from_movements,
)
from myntos.domain.lager.service.warehouses import (
    _ensure_inventory_account,
    _ensure_lager_journal,
    _get_po_loaded,
    _get_product,
    _get_supplier,
    _get_warehouse,
    create_warehouse,
    delete_warehouse,
    list_item_settings,
    list_warehouses,
    update_warehouse,
    upsert_item_settings,
)

__all__ = [
    "INVENTORY_ASSET_ACCOUNT",
    "INVENTORY_ASSET_DESCRIPTION",
    "INVENTORY_CHANGE_ACCOUNT",
    "INVENTORY_CHANGE_DESCRIPTION",
    "LAGER_JOURNAL_DESCRIPTION",
    "LAGER_JOURNAL_ID",
    "LAGER_JOURNAL_TYPE",
    "QTY_STEP",
    "QTY_ZERO",
    "STOCKTAKE_VOUCHER_TYPE",
    "UNSET",
    "GoodsReceiptLineInput",
    "PurchaseOrderLineInput",
    "StockLevelRow",
    "StockOverview",
    "StocktakeItemInput",
    "StocktakeLineResult",
    "StocktakeResult",
    "StocktakeReversalResult",
    "ValuationResult",
    "_UnsetType",
    "_build_po_lines",
    "_check_money",
    "_check_qty",
    "_clean_text",
    "_ensure_inventory_account",
    "_ensure_lager_journal",
    "_format_address",
    "_get_po_loaded",
    "_get_product",
    "_get_supplier",
    "_get_warehouse",
    "_next_po_number",
    "build_pick_list_pdf",
    "build_purchase_order_pdf",
    "compute_stock_valuation",
    "create_purchase_order",
    "create_warehouse",
    "delete_warehouse",
    "get_purchase_order",
    "get_stock_overview",
    "list_item_settings",
    "list_movements",
    "list_purchase_orders",
    "list_warehouses",
    "perform_stocktake",
    "receive_purchase_order",
    "record_movement",
    "reverse_stocktake_voucher",
    "transfer_stock",
    "update_purchase_order",
    "update_purchase_order_status",
    "update_warehouse",
    "upsert_item_settings",
    "valuation_from_movements",
]
