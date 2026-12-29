"""Constants, value objects, and pure Decimal/text validation for inventory operations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Final

from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.lager.errors import InvalidLagerDataError
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money

QTY_STEP = Decimal("0.001")
QTY_ZERO = Decimal("0.000")
# Ceiling matching STOCK_QTY = Numeric(14, 3) (11 integer digits + 3 fractional).
_MAX_STOCK_QTY = Decimal("99999999999.999")
_MAX_PG_INT32: Final[int] = 2_147_483_647
_RESERVED_BATCH_PREFIXES: Final[tuple[str, ...]] = ("VARETELLING-", "REV-VARETELLING-")


def _is_valid_pg_int32(value: int) -> bool:
    return 1 <= value <= _MAX_PG_INT32


def _check_date(value: date) -> date:
    if not 2000 <= value.year <= 2100:
        raise InvalidLagerDataError(f"datoen {value.isoformat()} er utenfor gyldig område")
    return value


INVENTORY_ASSET_ACCOUNT: Final[str] = "1460"
INVENTORY_ASSET_DESCRIPTION: Final[str] = "Varelager"
INVENTORY_CHANGE_ACCOUNT: Final[str] = "4300"
INVENTORY_CHANGE_DESCRIPTION: Final[str] = "Innkjøp av varer for videresalg"

LAGER_JOURNAL_ID: Final[str] = "LAGER"
LAGER_JOURNAL_DESCRIPTION: Final[str] = "Lager og varetelling"
LAGER_JOURNAL_TYPE: Final[str] = "lager"
STOCKTAKE_VOUCHER_TYPE: Final[str] = "varetelling"


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()


@dataclass(frozen=True)
class ValuationResult:
    """Computed live stock quantity, average unit cost, and total NOK valuation."""

    on_hand_qty: Decimal
    unit_cost: Decimal
    inventory_value_nok: Decimal


@dataclass(frozen=True)
class StockLevelRow:
    """One live stock position for a ``(warehouse, product)`` pair."""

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


@dataclass(frozen=True)
class StockOverview:
    """Company-wide (or single-warehouse) live inventory and 1460 valuation summary."""

    company_id: int
    warehouse_count: int
    tracked_sku_count: int
    low_stock_count: int
    total_inventory_value_nok: Decimal
    rows: list[StockLevelRow]


@dataclass(frozen=True)
class PurchaseOrderLineInput:
    """Input for creating or updating one purchase order line."""

    description: str
    ordered_qty: Decimal
    unit_price: Decimal
    product_id: int | None = None
    tax_code: str = "1"


@dataclass(frozen=True)
class GoodsReceiptLineInput:
    """Input for receiving goods against one purchase order line."""

    line_id: int
    receive_qty: Decimal
    unit_cost: Decimal | None = None


@dataclass(frozen=True)
class StocktakeItemInput:
    """One physically counted item in a stocktake (varetelling)."""

    product_id: int
    counted_qty: Decimal
    unit_cost_override: Decimal | None = None


@dataclass(frozen=True)
class StocktakeLineResult:
    """Variance and valuation result for one counted product."""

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


@dataclass(frozen=True)
class StocktakeResult:
    """Full result of a stocktake (varetelling), including optional 1460/4300 voucher."""

    company_id: int
    warehouse_id: int
    warehouse_name: str
    counted_on: date
    reference: str
    lines: list[StocktakeLineResult]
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
    #: The saved count list (:class:`~myntos.domain.lager.models.StockCount`).
    count_id: int


@dataclass(frozen=True)
class StocktakeReversalResult:
    """Result of reversing a posted stocktake (varetelling) voucher and its movements."""

    company_id: int
    original_voucher_id: int
    original_voucher_no: str
    reversal_voucher_id: int
    reversal_voucher_no: str
    journal_id: str
    reversed_on: date
    reason: str
    compensating_movement_ids: list[int]


def _check_qty(
    value: Decimal, *, field: str, allow_zero: bool = False, allow_negative: bool = False
) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidLagerDataError(f"{field} må være et gyldig tall")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidLagerDataError("antallet er for stort")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -3:
        raise InvalidLagerDataError(f"{field} kan ha maks tre desimaler")
    if abs(value) > _MAX_STOCK_QTY:
        raise InvalidLagerDataError("antallet er for stort")
    quantized = value.quantize(QTY_STEP, rounding=ROUND_HALF_UP)
    if not allow_negative and quantized < QTY_ZERO:
        raise InvalidLagerDataError(f"{field} kan ikke være negativt")
    if not allow_zero and quantized == QTY_ZERO:
        raise InvalidLagerDataError(f"{field} kan ikke være 0")
    return quantized


def _check_money(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidLagerDataError(f"{field} må være et gyldig beløp")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidLagerDataError("beløpet er for stort")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidLagerDataError(f"{field} kan ha maks to desimaler (øre)")
    if value < ZERO:
        raise InvalidLagerDataError(f"{field} kan ikke være negativt")
    if value > _MAX_MONEY_AMOUNT:
        raise InvalidLagerDataError("beløpet er for stort")
    return quantize_money(value)


def _check_extended_money(qty: Decimal, unit_cost: Decimal) -> Decimal:
    """Multiply ``abs(qty) * unit_cost`` within the ``_MAX_MONEY_AMOUNT`` safety envelope."""
    try:
        extended = quantize_money(abs(qty) * unit_cost)
    except InvalidOperation as exc:
        raise InvalidLagerDataError("beløpet er for stort") from exc
    if extended > _MAX_MONEY_AMOUNT:
        raise InvalidLagerDataError("beløpet er for stort")
    return extended


def _clean_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise InvalidLagerDataError(f"teksten kan være maks {max_len} tegn")
    return cleaned


def _check_user_batch_number(value: str | None) -> str | None:
    """Clean a caller-supplied batch number and reject system stocktake prefixes."""
    cleaned = _clean_text(value, max_len=64)
    if cleaned is not None and cleaned.upper().startswith(_RESERVED_BATCH_PREFIXES):
        raise InvalidLagerDataError(
            "batchnummer kan ikke starte med reservert prefiks VARETELLING- eller REV-VARETELLING-"
        )
    return cleaned
