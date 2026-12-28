"""Stocktaking (varetelling) variance computation and optional 1460/4300 ledger posting."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.formatting import format_kroner
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.lager.errors import (
    InvalidLagerDataError,
    StocktakeReconciliationConfirmationRequiredError,
)
from myntos.domain.lager.models import (
    MovementKind,
    StockItemSettings,
    StockMovement,
    ValuationMethod,
    Warehouse,
)
from myntos.domain.lager.service.counts import VALUED_BY_PERSON, save_count
from myntos.domain.lager.service.types import (
    INVENTORY_ASSET_ACCOUNT,
    INVENTORY_ASSET_DESCRIPTION,
    INVENTORY_CHANGE_ACCOUNT,
    INVENTORY_CHANGE_DESCRIPTION,
    LAGER_JOURNAL_ID,
    QTY_STEP,
    QTY_ZERO,
    STOCKTAKE_VOUCHER_TYPE,
    StocktakeItemInput,
    StocktakeLineResult,
    StocktakeResult,
    StocktakeReversalResult,
    _check_money,
    _check_qty,
    _clean_text,
)
from myntos.domain.lager.service.valuation import (
    valuation_from_movements as _valuation_from_movements,
)
from myntos.domain.lager.service.warehouses import (
    _ensure_inventory_account,
    _ensure_lager_journal,
    _get_product,
    _get_warehouse,
)
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import AlreadyReversedError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.produkter.models import Product

_MIN_REVERSAL_REASON = 5
_MAX_REVERSAL_REASON = 4000
_STOCKTAKE_BATCH_PREFIX = "VARETELLING-"
_STOCKTAKE_REV_BATCH_PREFIX = "REV-VARETELLING-"


@dataclass(frozen=True)
class _PlannedMovement:
    warehouse_id: int
    product_id: int
    quantity_delta: Decimal
    unit_cost: Decimal
    reference: str
    moved_on: date


@dataclass(frozen=True)
class _PlannedLine:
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
    movements: tuple[_PlannedMovement, ...]


async def _ledger_inventory_balance_as_of(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date,
) -> Decimal:
    """Return cumulative posted debit-minus-credit balance on account 1460 through ``as_of``."""
    debit, credit = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number == INVENTORY_ASSET_ACCOUNT,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of,
            )
        )
    ).one()
    return quantize_money(Decimal(str(debit)) - Decimal(str(credit)))


async def _company_inventory_value_as_of(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date,
    value_overrides: dict[tuple[int, int], Decimal] | None = None,
) -> Decimal:
    """Compute total company inventory valuation across all warehouses through ``as_of``.

    Uses the same movement-based valuation engine as :func:`get_stock_overview` so
    reconciling account ``1460 Varelager`` during stocktaking aligns the general
    ledger with the lager module's periodic stock value. Entries in
    ``value_overrides`` (keyed by ``(warehouse_id, product_id)``) honor explicit
    ``unit_cost_override`` write-downs/revaluations from the current stocktake.
    """
    movements = list(
        await db.scalars(
            select(StockMovement)
            .where(
                StockMovement.company_id == company.id,
                StockMovement.moved_on <= as_of,
            )
            .order_by(StockMovement.moved_on.asc(), StockMovement.id.asc())
        )
    )
    grouped: dict[tuple[int, int], list[StockMovement]] = defaultdict(list)
    for mov in movements:
        grouped[(mov.warehouse_id, mov.product_id)].append(mov)

    overrides = value_overrides or {}
    for key in overrides:
        grouped.setdefault(key, [])

    if not grouped:
        return ZERO

    product_ids = {prod_id for _, prod_id in grouped}
    products_by_id = {
        p.id: p
        for p in await db.scalars(
            select(Product).where(
                Product.company_id == company.id,
                Product.id.in_(product_ids),
            )
        )
    }
    settings_by_prod = {
        s.product_id: s
        for s in await db.scalars(
            select(StockItemSettings).where(
                StockItemSettings.company_id == company.id,
                StockItemSettings.product_id.in_(product_ids),
            )
        )
    }

    total = ZERO
    for (wh_id, prod_id), movs in grouped.items():
        if (wh_id, prod_id) in overrides:
            total = quantize_money(total + overrides[(wh_id, prod_id)])
            continue
        prod = products_by_id.get(prod_id)
        if prod is None:
            continue
        item_set = settings_by_prod.get(prod_id)
        method = (
            item_set.valuation_method
            if item_set is not None
            else ValuationMethod.VEKTET_SNITT.value
        )
        val = _valuation_from_movements(
            movs,
            method=method,
            fallback_unit_cost=prod.cost_price or ZERO,
        )
        total = quantize_money(total + val.inventory_value_nok)
    return total


async def perform_stocktake(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    counted_on: date,
    items: Sequence[StocktakeItemInput],
    reference: str | None = None,
    post_to_ledger: bool = False,
    confirm_ledger_reconciliation: bool = False,
    created_by_user_id: int | None = None,
) -> StocktakeResult:
    """Count stock against book balance, record ``telling`` rows, and optionally post 1460/4300.

    The count list is always saved (:func:`~myntos.domain.lager.service.counts.save_count`),
    also when nothing differed: it is the documentation of the stock.

    Computes ``current_1460_balance``, ``target_1460_balance``, ``ledger_delta``,
    and ``ledger_reconciliation_diff = ledger_delta - total_variance_value_nok``
    before mutating stock movements or the ledger. When ``post_to_ledger=True``
    and ``ledger_delta != total_variance_value_nok`` (for instance when account
    1460 holds stock outside the counted/tracked stock module), raises
    :class:`StocktakeReconciliationConfirmationRequiredError` unless
    ``confirm_ledger_reconciliation=True`` so partial counts can never silently
    write off the rest of account 1460.
    """
    if not items:
        raise InvalidLagerDataError("varetellingen må inneholde minst ett produkt")
    # Serialize concurrent stocktakes and stock movements per company so live
    # on-hand balances and GL 1460 reconciliation cannot double-post variances.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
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

    planned_lines: list[_PlannedLine] = []
    value_overrides: dict[tuple[int, int], Decimal] = {}
    valuations: dict[int, str] = {}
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
        book_val = _valuation_from_movements(
            existing_movs,
            method=method,
            fallback_unit_cost=product.cost_price or ZERO,
        )
        unit_cost = (
            _check_money(item.unit_cost_override, field="Enhetskost")
            if item.unit_cost_override is not None
            else (
                book_val.unit_cost
                if (book_val.on_hand_qty > QTY_ZERO or book_val.unit_cost > ZERO)
                else (product.cost_price or ZERO)
            )
        )
        variance_qty = (counted_qty - book_val.on_hand_qty).quantize(
            QTY_STEP, rounding=ROUND_HALF_UP
        )
        book_value_nok = book_val.inventory_value_nok

        planned_movs: list[_PlannedMovement] = []
        cost_revalued = (
            item.unit_cost_override is not None
            and counted_qty > QTY_ZERO
            and (
                unit_cost != book_val.unit_cost
                or quantize_money(counted_qty * unit_cost) != book_value_nok
            )
        )
        if cost_revalued:
            # Persist the unit-cost write-down/revaluation in the movement log
            # via a paired telling reset (-book_qty @ old cost, +counted_qty @
            # new cost) so subsequent stocktakes and live stock overviews never
            # revert a written-down inventory back up to its pre-write-down cost.
            if book_val.on_hand_qty > QTY_ZERO:
                planned_movs.append(
                    _PlannedMovement(
                        warehouse_id=warehouse.id,
                        product_id=product.id,
                        quantity_delta=-book_val.on_hand_qty,
                        unit_cost=book_val.unit_cost,
                        reference=ref_text,
                        moved_on=counted_on,
                    )
                )
                in_delta = counted_qty
            else:
                in_delta = (counted_qty - book_val.on_hand_qty).quantize(
                    QTY_STEP, rounding=ROUND_HALF_UP
                )
            planned_movs.append(
                _PlannedMovement(
                    warehouse_id=warehouse.id,
                    product_id=product.id,
                    quantity_delta=in_delta,
                    unit_cost=unit_cost,
                    reference=ref_text,
                    moved_on=counted_on,
                )
            )
        elif variance_qty != QTY_ZERO:
            planned_movs.append(
                _PlannedMovement(
                    warehouse_id=warehouse.id,
                    product_id=product.id,
                    quantity_delta=variance_qty,
                    unit_cost=unit_cost,
                    reference=ref_text,
                    moved_on=counted_on,
                )
            )

        if item.unit_cost_override is not None:
            counted_value_nok = quantize_money(counted_qty * unit_cost)
        elif planned_movs:
            simulated = [
                *existing_movs,
                *[
                    StockMovement(
                        company_id=company.id,
                        warehouse_id=pm.warehouse_id,
                        product_id=pm.product_id,
                        movement_kind=MovementKind.TELLING.value,
                        quantity_delta=pm.quantity_delta,
                        unit_cost=pm.unit_cost,
                        reference=pm.reference,
                        moved_on=pm.moved_on,
                    )
                    for pm in planned_movs
                ],
            ]
            post_val = _valuation_from_movements(
                simulated,
                method=method,
                fallback_unit_cost=product.cost_price or ZERO,
            )
            counted_value_nok = post_val.inventory_value_nok
        else:
            counted_value_nok = book_value_nok

        value_overrides[(warehouse.id, product.id)] = counted_value_nok
        valuations[product.id] = method if unit_cost == book_val.unit_cost else VALUED_BY_PERSON
        variance_value_nok = quantize_money(counted_value_nok - book_value_nok)

        total_book_value = quantize_money(total_book_value + book_value_nok)
        total_counted_value = quantize_money(total_counted_value + counted_value_nok)
        total_variance_value = quantize_money(total_variance_value + variance_value_nok)
        planned_lines.append(
            _PlannedLine(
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
                movements=tuple(planned_movs),
            )
        )

    # Always compute the resulting 1460 impact before writing anything so callers
    # see exact reconciliation figures and partial counts cannot silently expense
    # untracked stock sitting on account 1460.
    target_1460 = await _company_inventory_value_as_of(
        db,
        company=company,
        as_of=counted_on,
        value_overrides=value_overrides,
    )
    current_1460 = await _ledger_inventory_balance_as_of(
        db,
        company=company,
        as_of=counted_on,
    )
    ledger_delta = quantize_money(target_1460 - current_1460)
    ledger_reconciliation_diff = quantize_money(ledger_delta - total_variance_value)

    if post_to_ledger and ledger_reconciliation_diff != ZERO and not confirm_ledger_reconciliation:
        raise StocktakeReconciliationConfirmationRequiredError(
            f"Telleavviket for de talte varene er {format_kroner(total_variance_value)} kr, "
            f"men bokføring vil justere hovedbokskonto 1460 fra {format_kroner(current_1460)} kr "
            f"til {format_kroner(target_1460)} kr (bokført beholdningsendring "
            f"{format_kroner(ledger_delta)} kr, avvik "
            f"{format_kroner(ledger_reconciliation_diff)} kr). Dette skjer når konto 1460 "
            "inneholder varelager som ikke samsvarer med lagermodulen. Bekreft bare hvis konto "
            "1460 faktisk skal justeres til lagermodulens totale verdi."
        )

    voucher_id: int | None = None
    voucher_no: str | None = None
    journal_id: str | None = None
    posted = False

    if post_to_ledger and ledger_delta != ZERO:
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
        abs_delta = abs(ledger_delta)
        voucher_desc = f"Varetelling {warehouse.name}: {ref_text}"[:255]

        if ledger_delta > ZERO:
            tx_lines = [
                TransactionLine(
                    record_id="1",
                    account=acct_1460,
                    description=f"Lagerøkning ved varetelling ({warehouse.code})"[:255],
                    debit=abs_delta,
                    credit=ZERO,
                ),
                TransactionLine(
                    record_id="2",
                    account=acct_4300,
                    description=f"Beholdningsendring ved varetelling ({warehouse.code})"[:255],
                    debit=ZERO,
                    credit=abs_delta,
                ),
            ]
        else:
            tx_lines = [
                TransactionLine(
                    record_id="1",
                    account=acct_4300,
                    description=f"Lagersvinn / nedgang ved varetelling ({warehouse.code})"[:255],
                    debit=abs_delta,
                    credit=ZERO,
                ),
                TransactionLine(
                    record_id="2",
                    account=acct_1460,
                    description=f"Reduksjon varelager ved varetelling ({warehouse.code})"[:255],
                    debit=ZERO,
                    credit=abs_delta,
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
            source_document_id=f"{_STOCKTAKE_BATCH_PREFIX}{warehouse.id}",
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
                    f"({warehouse.code}) per {counted_on.isoformat()}: hovedbok 1460 før telling "
                    f"{current_1460} kr, samlet varelagerverdi {target_1460} kr, "
                    f"beholdningsendring {ledger_delta} kr "
                    f"(telleavvik for talte varer {total_variance_value} kr)."
                ),
            )
        )
        await db.flush()
        voucher_id = tx.id
        voucher_no = tx.transaction_id
        journal_id = journal.journal_id
        posted = True

    stocktake_batch = f"{_STOCKTAKE_BATCH_PREFIX}{voucher_id}" if voucher_id is not None else None
    line_results: list[StocktakeLineResult] = []
    for pl in planned_lines:
        movement_id: int | None = None
        for pm in pl.movements:
            mov = StockMovement(
                company_id=company.id,
                warehouse_id=pm.warehouse_id,
                product_id=pm.product_id,
                movement_kind=MovementKind.TELLING.value,
                quantity_delta=pm.quantity_delta,
                unit_cost=pm.unit_cost,
                reference=pm.reference,
                batch_number=stocktake_batch,
                moved_on=pm.moved_on,
                created_by_user_id=created_by_user_id,
            )
            db.add(mov)
            await db.flush()
            movement_id = mov.id
        line_results.append(
            StocktakeLineResult(
                product_id=pl.product_id,
                product_number=pl.product_number,
                product_name=pl.product_name,
                unit=pl.unit,
                book_qty=pl.book_qty,
                counted_qty=pl.counted_qty,
                variance_qty=pl.variance_qty,
                unit_cost=pl.unit_cost,
                book_value_nok=pl.book_value_nok,
                counted_value_nok=pl.counted_value_nok,
                variance_value_nok=pl.variance_value_nok,
                movement_id=movement_id,
            )
        )

    count = await save_count(
        db,
        company=company,
        warehouse=warehouse,
        counted_on=counted_on,
        reference=ref_text,
        lines=line_results,
        valuations=valuations,
        book_value_nok=total_book_value,
        counted_value_nok=total_counted_value,
        voucher_id=voucher_id,
        created_by_user_id=created_by_user_id,
    )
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
        current_1460_balance=current_1460,
        target_1460_balance=target_1460,
        ledger_delta=ledger_delta,
        ledger_reconciliation_diff=ledger_reconciliation_diff,
        posted_to_ledger=posted,
        voucher_id=voucher_id,
        voucher_no=voucher_no,
        journal_id=journal_id,
        count_id=count.id,
    )


async def _find_stocktake_movements(
    db: AsyncSession, *, company: Company, original: Transaction
) -> list[StockMovement]:
    """Return ``telling`` movements created by ``original`` (tagged or legacy fallback)."""
    tagged = list(
        await db.scalars(
            select(StockMovement)
            .where(
                StockMovement.company_id == company.id,
                StockMovement.movement_kind == MovementKind.TELLING.value,
                StockMovement.batch_number == f"{_STOCKTAKE_BATCH_PREFIX}{original.id}",
            )
            .order_by(StockMovement.id.asc())
        )
    )
    if tagged:
        return tagged

    # Legacy stocktakes posted before batch tagging formatted description as
    # "Varetelling <warehouse.name>: <ref_text>" on original.gl_posting_date.
    desc = (original.description or "").strip()
    if not desc.startswith("Varetelling ") or ": " not in desc:
        return []
    wh_name, ref_text = desc.removeprefix("Varetelling ").split(": ", 1)
    wh = await db.scalar(
        select(Warehouse).where(Warehouse.company_id == company.id, Warehouse.name == wh_name)
    )
    if wh is None:
        return []
    return list(
        await db.scalars(
            select(StockMovement)
            .where(
                StockMovement.company_id == company.id,
                StockMovement.warehouse_id == wh.id,
                StockMovement.movement_kind == MovementKind.TELLING.value,
                StockMovement.moved_on == original.gl_posting_date,
                StockMovement.reference == ref_text[:120],
                StockMovement.batch_number.is_(None),
            )
            .order_by(StockMovement.id.asc())
        )
    )


async def reverse_stocktake_voucher(
    db: AsyncSession,
    *,
    company: Company,
    voucher_id: int,
    reason: str,
    created_by_user_id: int | None = None,
) -> StocktakeReversalResult:
    """Reverse a posted ``LAGER`` stocktake voucher and its stock movements atomically."""
    cleaned_reason = (reason or "").strip()
    if len(cleaned_reason) < _MIN_REVERSAL_REASON:
        raise InvalidLagerDataError(
            f"begrunnelsen for reversering må være minst {_MIN_REVERSAL_REASON} tegn "
            "(bokføringsforskriften § 5-12)"
        )
    if len(cleaned_reason) > _MAX_REVERSAL_REASON:
        raise InvalidLagerDataError(f"begrunnelsen kan være høyst {_MAX_REVERSAL_REASON} tegn")

    # Serialize inventory writers per company (Company -> Journal) so stocktake
    # reversal cannot race with concurrent stocktakes, movements, or transfers.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    journal_code = await db.scalar(
        select(Journal.journal_id).where(
            Journal.id == original.journal_id, Journal.company_id == company.id
        )
    )
    if journal_code != LAGER_JOURNAL_ID or original.voucher_type != STOCKTAKE_VOUCHER_TYPE:
        raise InvalidLagerDataError("bilaget er ikke et varetellingsbilag")
    if original.reverses_transaction_pk is not None:
        raise AlreadyReversedError("et reverseringsbilag kan ikke reverseres på nytt")

    await db.execute(select(Journal.id).where(Journal.id == original.journal_id).with_for_update())
    existing_rev = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if existing_rev is not None:
        raise AlreadyReversedError("varetellingsbilaget er allerede reversert")

    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    reversal_no = await ledger_service._next_voucher_number(
        db, original.journal_id, financial_year.year
    )
    rev_desc = f"Reversering av {original.transaction_id}: {original.description}"[:255]
    reversal = posting.build_reversal(
        original,
        transaction_id=reversal_no,
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=rev_desc,
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()
    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=reversal.id,
            text=cleaned_reason,
        )
    )

    # Insert compensating opposite stock movements in reverse order so both
    # single-row variances and paired unit-cost resets unwind cleanly.
    orig_movements = await _find_stocktake_movements(db, company=company, original=original)
    compensating_ids: list[int] = []
    rev_ref = f"Reversering av {original.transaction_id}"[:120]
    rev_batch = f"{_STOCKTAKE_REV_BATCH_PREFIX}{original.id}"
    for orig_mov in reversed(orig_movements):
        comp = StockMovement(
            company_id=company.id,
            warehouse_id=orig_mov.warehouse_id,
            product_id=orig_mov.product_id,
            movement_kind=MovementKind.JUSTERING.value,
            quantity_delta=-orig_mov.quantity_delta,
            unit_cost=orig_mov.unit_cost,
            reference=rev_ref,
            batch_number=rev_batch,
            moved_on=original.gl_posting_date,
            created_by_user_id=created_by_user_id,
        )
        db.add(comp)
        await db.flush()
        compensating_ids.append(comp.id)

    await db.flush()
    return StocktakeReversalResult(
        company_id=company.id,
        original_voucher_id=original.id,
        original_voucher_no=original.transaction_id,
        reversal_voucher_id=reversal.id,
        reversal_voucher_no=reversal.transaction_id,
        journal_id=LAGER_JOURNAL_ID,
        reversed_on=reversal.gl_posting_date,
        reason=cleaned_reason,
        compensating_movement_ids=compensating_ids,
    )
