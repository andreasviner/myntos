"""Stocktaking (varetelling) variance computation and optional 1460/4300 ledger posting."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.lager.errors import InvalidLagerDataError
from myntos.domain.lager.models import (
    MovementKind,
    StockItemSettings,
    StockMovement,
    ValuationMethod,
)
from myntos.domain.lager.service.types import (
    INVENTORY_ASSET_ACCOUNT,
    INVENTORY_ASSET_DESCRIPTION,
    INVENTORY_CHANGE_ACCOUNT,
    INVENTORY_CHANGE_DESCRIPTION,
    QTY_STEP,
    QTY_ZERO,
    STOCKTAKE_VOUCHER_TYPE,
    StocktakeItemInput,
    StocktakeLineResult,
    StocktakeResult,
    _check_money,
    _check_qty,
    _clean_text,
)
from myntos.domain.lager.service.valuation import compute_stock_valuation
from myntos.domain.lager.service.warehouses import (
    _ensure_inventory_account,
    _ensure_lager_journal,
    _get_product,
    _get_warehouse,
)
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import AccountType, Company, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money


async def perform_stocktake(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    counted_on: date,
    items: Sequence[StocktakeItemInput],
    reference: str | None = None,
    post_to_ledger: bool = False,
    created_by_user_id: int | None = None,
) -> StocktakeResult:
    """Count stock against book balance, record ``telling`` rows, and optionally post 1460/4300."""
    if not items:
        raise InvalidLagerDataError("varetellingen må inneholde minst ett produkt")
    warehouse = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)

    seen_products: set[int] = set()
    for item in items:
        if item.product_id in seen_products:
            raise InvalidLagerDataError(
                f"produkt {item.product_id} kan bare telles en gang per varetelling"
            )
        seen_products.add(item.product_id)

    ref_text = _clean_text(reference, max_len=120) or f"Varetelling {counted_on.isoformat()}"

    # Validate period lock & financial year up front if ledger posting is requested so
    # locked months refuse cleanly before writing stock movements.
    financial_year = None
    if post_to_ledger:
        financial_year = await ledger_service.ensure_financial_year(
            db, company, counted_on.year, on=counted_on
        )

    settings_by_prod = {
        s.product_id: s
        for s in await db.scalars(
            select(StockItemSettings).where(
                StockItemSettings.company_id == company.id,
                StockItemSettings.product_id.in_(seen_products),
            )
        )
    }

    line_results: list[StocktakeLineResult] = []
    total_book_value = ZERO
    total_counted_value = ZERO
    total_variance_value = ZERO

    for item in items:
        product = await _get_product(db, company=company, product_id=item.product_id)
        counted_qty = _check_qty(item.counted_qty, field="Talt antall", allow_zero=True)
        existing_movs = list(
            await db.scalars(
                select(StockMovement)
                .where(
                    StockMovement.company_id == company.id,
                    StockMovement.warehouse_id == warehouse.id,
                    StockMovement.product_id == product.id,
                    # Only include movements on or before counted_on so backdated
                    # year-end stocktakes do not compare against later receipts/issues.
                    StockMovement.moved_on <= counted_on,
                )
                .order_by(StockMovement.moved_on.asc(), StockMovement.id.asc())
            )
        )
        item_set = settings_by_prod.get(product.id)
        method = (
            item_set.valuation_method
            if item_set is not None
            else ValuationMethod.VEKTET_SNITT.value
        )
        book_val = compute_stock_valuation(
            [(m.quantity_delta, m.unit_cost) for m in existing_movs],
            method=method,
            fallback_unit_cost=product.cost_price or ZERO,
        )
        unit_cost = (
            _check_money(item.unit_cost_override, field="Enhetskost")
            if item.unit_cost_override is not None
            else (book_val.unit_cost if book_val.unit_cost > ZERO else (product.cost_price or ZERO))
        )
        variance_qty = (counted_qty - book_val.on_hand_qty).quantize(
            QTY_STEP, rounding=ROUND_HALF_UP
        )
        book_value_nok = book_val.inventory_value_nok
        counted_value_nok = quantize_money(counted_qty * unit_cost)
        variance_value_nok = quantize_money(counted_value_nok - book_value_nok)

        movement_id: int | None = None
        if variance_qty != QTY_ZERO:
            mov = StockMovement(
                company_id=company.id,
                warehouse_id=warehouse.id,
                product_id=product.id,
                movement_kind=MovementKind.TELLING.value,
                quantity_delta=variance_qty,
                unit_cost=unit_cost,
                reference=ref_text,
                moved_on=counted_on,
                created_by_user_id=created_by_user_id,
            )
            db.add(mov)
            await db.flush()
            movement_id = mov.id

        total_book_value = quantize_money(total_book_value + book_value_nok)
        total_counted_value = quantize_money(total_counted_value + counted_value_nok)
        total_variance_value = quantize_money(total_variance_value + variance_value_nok)
        line_results.append(
            StocktakeLineResult(
                product_id=product.id,
                product_number=product.product_number,
                product_name=product.name,
                unit=product.unit,
                book_qty=book_val.on_hand_qty,
                counted_qty=counted_qty,
                variance_qty=variance_qty,
                unit_cost=unit_cost,
                book_value_nok=book_value_nok,
                counted_value_nok=counted_value_nok,
                variance_value_nok=variance_value_nok,
                movement_id=movement_id,
            )
        )

    voucher_id: int | None = None
    voucher_no: str | None = None
    journal_id: str | None = None
    posted = False

    if post_to_ledger and total_variance_value != ZERO:
        assert financial_year is not None  # noqa: S101
        acct_1460 = await _ensure_inventory_account(
            db,
            company=company,
            number=INVENTORY_ASSET_ACCOUNT,
            description=INVENTORY_ASSET_DESCRIPTION,
            account_type=AccountType.EIENDEL,
            created_by_user_id=created_by_user_id,
        )
        acct_4300 = await _ensure_inventory_account(
            db,
            company=company,
            number=INVENTORY_CHANGE_ACCOUNT,
            description=INVENTORY_CHANGE_DESCRIPTION,
            account_type=AccountType.KOSTNAD,
            created_by_user_id=created_by_user_id,
        )
        journal = await _ensure_lager_journal(db, company)
        abs_var = abs(total_variance_value)
        voucher_desc = f"Varetelling {warehouse.name}: {ref_text}"[:255]

        if total_variance_value > ZERO:
            tx_lines = [
                TransactionLine(
                    record_id="1",
                    account=acct_1460,
                    description=f"Lagerøkning ved varetelling ({warehouse.code})"[:255],
                    debit=abs_var,
                    credit=ZERO,
                ),
                TransactionLine(
                    record_id="2",
                    account=acct_4300,
                    description=f"Beholdningsendring ved varetelling ({warehouse.code})"[:255],
                    debit=ZERO,
                    credit=abs_var,
                ),
            ]
        else:
            tx_lines = [
                TransactionLine(
                    record_id="1",
                    account=acct_4300,
                    description=f"Lagersvinn / nedgang ved varetelling ({warehouse.code})"[:255],
                    debit=abs_var,
                    credit=ZERO,
                ),
                TransactionLine(
                    record_id="2",
                    account=acct_1460,
                    description=f"Reduksjon varelager ved varetelling ({warehouse.code})"[:255],
                    debit=ZERO,
                    credit=abs_var,
                ),
            ]

        tx = Transaction(
            journal_id=journal.id,
            transaction_id=await ledger_service._next_voucher_number(
                db, journal.id, financial_year.year
            ),
            financial_year=financial_year.year,
            period=counted_on.month,
            transaction_date=counted_on,
            gl_posting_date=counted_on,
            description=voucher_desc,
            voucher_type=STOCKTAKE_VOUCHER_TYPE,
            created_by_user_id=created_by_user_id,
            lines=tx_lines,
        )
        posting.post(tx)
        db.add(tx)
        await db.flush()
        db.add(
            VoucherExplanation(
                company_id=company.id,
                transaction_pk=tx.id,
                text=(
                    f"Automatisk beholdningsendring fra varetelling på lager {warehouse.name} "
                    f"({warehouse.code}) per {counted_on.isoformat()}: bokført verdi "
                    f"{total_book_value} kr, talt verdi {total_counted_value} kr, "
                    f"avvik {total_variance_value} kr."
                ),
            )
        )
        await db.flush()
        voucher_id = tx.id
        voucher_no = tx.transaction_id
        journal_id = journal.journal_id
        posted = True

    return StocktakeResult(
        company_id=company.id,
        warehouse_id=warehouse.id,
        warehouse_name=warehouse.name,
        counted_on=counted_on,
        reference=ref_text,
        lines=line_results,
        total_book_value_nok=total_book_value,
        total_counted_value_nok=total_counted_value,
        total_variance_value_nok=total_variance_value,
        posted_to_ledger=posted,
        voucher_id=voucher_id,
        voucher_no=voucher_no,
        journal_id=journal_id,
    )
