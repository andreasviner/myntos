"""The count lists from stocktakes (varetellingslister), kept and read back.

Bokføringsforskriften § 6-1 asks for the list itself: each item's kind, quantity
with unit and value, the total, and how the values were calculated.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.identity.models import User
from myntos.domain.lager.models import StockCount, Warehouse
from myntos.domain.lager.service.types import StocktakeLineResult
from myntos.domain.ledger.models import Company, Transaction

#: The value is the counted quantity times a cost the person entered.
VALUED_BY_PERSON = "oppgitt"

_MAX_COUNTS = 200


@dataclass(frozen=True)
class StockCountLine:
    """One counted item as it was on the day. ``valuation``: how its value was calculated."""

    product_id: int
    product_number: str
    product_name: str
    unit: str
    book_qty: Decimal
    counted_qty: Decimal
    unit_cost: Decimal
    counted_value_nok: Decimal
    valuation: str


@dataclass(frozen=True)
class StockCountRecord:
    """A saved count list. ``reversed``: its voucher was reversed afterwards."""

    id: int
    company_id: int
    warehouse_id: int | None
    warehouse_name: str
    counted_on: date
    reference: str
    counted_by: str | None
    created_at: datetime
    lines: list[StockCountLine]
    book_value_nok: Decimal
    counted_value_nok: Decimal
    voucher_id: int | None
    voucher_no: str | None
    reversed: bool


async def save_count(
    db: AsyncSession,
    *,
    company: Company,
    warehouse: Warehouse,
    counted_on: date,
    reference: str,
    lines: list[StocktakeLineResult],
    valuations: Mapping[int, str],
    book_value_nok: Decimal,
    counted_value_nok: Decimal,
    voucher_id: int | None,
    created_by_user_id: int | None,
) -> StockCount:
    """Keep the list from one stocktake, also when nothing differed."""
    count = StockCount(
        company_id=company.id,
        warehouse_id=warehouse.id,
        warehouse_name=warehouse.name,
        counted_on=counted_on,
        reference=reference,
        lines=[
            {
                "product_id": line.product_id,
                "product_number": line.product_number,
                "product_name": line.product_name,
                "unit": line.unit,
                "book_qty": str(line.book_qty),
                "counted_qty": str(line.counted_qty),
                "unit_cost": str(line.unit_cost),
                "counted_value_nok": str(line.counted_value_nok),
                "valuation": valuations[line.product_id],
            }
            for line in lines
        ],
        book_value_nok=book_value_nok,
        counted_value_nok=counted_value_nok,
        transaction_pk=voucher_id,
        created_by_user_id=created_by_user_id,
    )
    db.add(count)
    await db.flush()
    return count


async def list_counts(
    db: AsyncSession,
    *,
    company: Company,
    first_day: date | None = None,
    last_day: date | None = None,
) -> list[StockCountRecord]:
    """The company's saved count lists, newest count first."""
    voucher = aliased(Transaction)
    reversal = aliased(Transaction)
    stmt = (
        select(StockCount, User.full_name, voucher.transaction_id, reversal.id)
        .outerjoin(User, User.id == StockCount.created_by_user_id)
        .outerjoin(voucher, voucher.id == StockCount.transaction_pk)
        .outerjoin(reversal, reversal.reverses_transaction_pk == StockCount.transaction_pk)
        .where(StockCount.company_id == company.id)
        .order_by(StockCount.counted_on.desc(), StockCount.id.desc())
        .limit(_MAX_COUNTS)
    )
    if first_day is not None:
        stmt = stmt.where(StockCount.counted_on >= first_day)
    if last_day is not None:
        stmt = stmt.where(StockCount.counted_on <= last_day)
    return [
        StockCountRecord(
            id=count.id,
            company_id=count.company_id,
            warehouse_id=count.warehouse_id,
            warehouse_name=count.warehouse_name,
            counted_on=count.counted_on,
            reference=count.reference,
            counted_by=counted_by,
            created_at=count.created_at,
            lines=[_line(raw) for raw in count.lines],
            book_value_nok=count.book_value_nok,
            counted_value_nok=count.counted_value_nok,
            voucher_id=count.transaction_pk,
            voucher_no=voucher_no,
            reversed=reversal_id is not None,
        )
        for count, counted_by, voucher_no, reversal_id in (await db.execute(stmt)).all()
    ]


def _line(raw: Mapping[str, object]) -> StockCountLine:
    return StockCountLine(
        product_id=int(str(raw["product_id"])),
        product_number=str(raw["product_number"]),
        product_name=str(raw["product_name"]),
        unit=str(raw["unit"]),
        book_qty=Decimal(str(raw["book_qty"])),
        counted_qty=Decimal(str(raw["counted_qty"])),
        unit_cost=Decimal(str(raw["unit_cost"])),
        counted_value_nok=Decimal(str(raw["counted_value_nok"])),
        valuation=str(raw["valuation"]),
    )
