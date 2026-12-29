"""Immutable ledger posting and audit-trail reversals for securities and broker transfers.

Every operation posts a balanced double-entry voucher in the company's ``VERD``
journal using exact ``Decimal`` arithmetic, enforces open financial years and
monthly period locks, and can only be undone by posting a linked reversal
voucher with a written explanation (bokføringsloven § 13).
"""

from __future__ import annotations

from collections import deque
from decimal import ROUND_HALF_UP, Decimal, localcontext

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    DIVIDEND_INCOME_ACCOUNT,
    FAIR_VALUE_DECREASE_ACCOUNT,
    FAIR_VALUE_INCREASE_ACCOUNT,
    FINANCIAL_WRITEDOWN_ACCOUNT,
    INTEREST_INCOME_ACCOUNT,
    OTHER_FINANCE_COST_ACCOUNT,
    OTHER_FINANCE_INCOME_ACCOUNT,
    SECURITY_GAIN_ACCOUNT,
    SECURITY_LOSS_ACCOUNT,
    VERDIPAPIR_BUY_VOUCHER_TYPE,
    VERDIPAPIR_DIVIDEND_VOUCHER_TYPE,
    VERDIPAPIR_SELL_VOUCHER_TYPE,
    VERDIPAPIR_VALUATION_VOUCHER_TYPE,
)
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import (
    AccountType,
    Company,
    Transaction,
    TransactionLine,
)
from myntos.domain.verdipapirer.errors import (
    InvalidOwnedSecurityError,
    SecurityStateError,
    SecurityTransactionNotFoundError,
)
from myntos.domain.verdipapirer.models import (
    OwnedSecurity,
    SecurityEventType,
    SecurityTransaction,
    SecurityType,
)

from ._common import (
    _CENT,
    _QTY_QUANT,
    _ZERO_QTY,
    MAX_MONEY,
    MAX_NOTE,
    MAX_QTY,
    ZERO,
    SecurityDividendInput,
    SecurityPurchaseInput,
    SecuritySaleInput,
    SecurityValuationInput,
    _check_explanation,
    _check_qty,
    _is_valid_pg_int32,
    _lock_open_company,
    _money,
    _numbered_lines,
    _positive_money,
    _reject_control_chars,
    _resolve_payment_account,
    _resolve_pnl_account,
    _resolve_security_asset_account,
    _verd_journal,
)
from .crud import get_security
from .tax import compute_sale_cost_basis
from .transfers import (
    record_account_transfer as record_account_transfer,
)
from .transfers import (
    reverse_account_transfer as reverse_account_transfer,
)

_SHARE_LIKE_TYPES: frozenset[str] = frozenset(
    {
        SecurityType.AKSJE_NORSK.value,
        SecurityType.AKSJE_UTENLANDSK.value,
        SecurityType.AKSJEFOND.value,
    }
)
_BOND_LIKE_TYPES: frozenset[str] = frozenset(
    {SecurityType.RENTEFOND.value, SecurityType.OBLIGASJON.value}
)


def _clean_note(note: str | None) -> str | None:
    _reject_control_chars(note, multiline=True)
    return (note or "").strip()[:MAX_NOTE] or None


def _checked_unit_price(gross: Decimal, qty: Decimal) -> Decimal:
    raw = gross / qty
    if not raw.is_finite() or raw > MAX_QTY:
        raise InvalidOwnedSecurityError("enhetsverdien er for stort")
    return raw.quantize(_QTY_QUANT, rounding=ROUND_HALF_UP)


async def record_security_purchase(
    db: AsyncSession,
    *,
    company: Company,
    security_id: int,
    data: SecurityPurchaseInput,
    created_by_user_id: int | None = None,
) -> tuple[OwnedSecurity, SecurityTransaction, Transaction]:
    """Post a security purchase: Dr security account (cost + kurtasje) / Cr bank or broker (1960).

    Per regnskapsloven § 5-4 and skatteloven § 10-32, brokerage commission
    (kurtasje) is capitalized into the security's acquisition cost.
    """
    company = await _lock_open_company(db, company)
    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
    qty = _check_qty(data.quantity, positive=True)
    gross = _positive_money(data.gross_amount, "kjøpesum")
    fee = _money(data.fee_amount, "kurtasje", signed=False)
    total_cost = (gross + fee).quantize(_CENT)
    next_cost = sec.acquisition_cost + total_cost
    if (
        total_cost > MAX_MONEY
        or next_cost > MAX_MONEY
        or next_cost + (sec.book_value_adjustment or ZERO) > MAX_MONEY
    ):
        raise InvalidOwnedSecurityError("beløpet er for stort")
    if sec.quantity + qty > MAX_QTY:
        raise InvalidOwnedSecurityError("antallet er for stort")
    ppu = _checked_unit_price(gross, qty)

    financial_year = await ledger_service.ensure_financial_year(
        db, company, data.event_date.year, on=data.event_date
    )
    asset_acc = await _resolve_security_asset_account(
        db, company=company, account_code=sec.account_code
    )
    payment_acc = await _resolve_payment_account(
        db,
        company=company,
        payment_account=data.payment_account or sec.broker_account_number,
    )
    journal = await _verd_journal(db, company)
    note = _clean_note(data.note)
    desc = f"Kjøp av {sec.name} ({qty.normalize()} stk)"
    if note:
        desc = f"{desc} - {note}"

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=data.event_date.month,
        transaction_date=data.event_date,
        gl_posting_date=data.event_date,
        description=desc[:255],
        voucher_type=VERDIPAPIR_BUY_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = _numbered_lines(
        [
            TransactionLine(
                account=asset_acc,
                description=f"Kjøp {sec.name} (inkl. kurtasje)"[:255]
                if fee > ZERO
                else f"Kjøp {sec.name}"[:255],
                debit=total_cost,
                credit=ZERO,
            ),
            TransactionLine(
                account=payment_acc,
                description=f"Betaling kjøp {sec.name}"[:255],
                debit=ZERO,
                credit=total_cost,
            ),
        ]
    )
    posting.post(tx)
    db.add(tx)
    await db.flush()

    event = SecurityTransaction(
        company_id=company.id,
        security_id=sec.id,
        event_type=SecurityEventType.KJOP.value,
        event_date=data.event_date,
        quantity=qty,
        price_per_unit=ppu,
        gross_amount=gross,
        fee_amount=fee,
        withholding_tax=ZERO,
        cost_basis_delta=total_cost,
        book_value_adjustment_delta=ZERO,
        realized_gain_loss=ZERO,
        payment_account_number=payment_acc.account_number,
        counter_account_number=asset_acc.account_number,
        transaction_pk=tx.id,
        note=note,
        created_by_user_id=created_by_user_id,
    )
    db.add(event)

    had_prior_holding = sec.quantity > _ZERO_QTY or any(
        t.reversal_transaction_pk is None for t in sec.transactions
    )
    sec.quantity = (sec.quantity + qty).quantize(_QTY_QUANT)
    sec.acquisition_cost = (sec.acquisition_cost + total_cost).quantize(_CENT)
    if (sec.acquired_on is None and not had_prior_holding) or (
        sec.acquired_on is not None and data.event_date < sec.acquired_on
    ):
        sec.acquired_on = data.event_date
    sec.disposed_on = None
    if sec.broker_account_number is None and payment_acc.account_number != "1920":
        sec.broker_account_number = payment_acc.account_number
    sec.updated_at = utc_now()
    await db.flush()
    refreshed = await get_security(db, company=company, security_id=sec.id, populate_existing=True)
    return refreshed, event, tx


async def record_security_sale(
    db: AsyncSession,
    *,
    company: Company,
    security_id: int,
    data: SecuritySaleInput,
    created_by_user_id: int | None = None,
) -> tuple[OwnedSecurity, SecurityTransaction, Transaction]:
    """Post a partial or full security sale with automatic FIFO/average cost and gain/loss.

    Debits bank/broker (net proceeds = gross - kurtasje), credits the security's
    balance-sheet account for the book value sold, and posts the realized gain
    (Cr 8074/8079) or loss (Dr 8174/8179) so the voucher balances to the exact øre.
    """
    company = await _lock_open_company(db, company)
    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
    sold_qty = _check_qty(data.quantity, positive=True)
    if sold_qty > sec.quantity:
        raise InvalidOwnedSecurityError(
            f"kan ikke selge {sold_qty.normalize()} andeler når beholdningen bare er "
            f"{sec.quantity.normalize()}"
        )
    gross = _money(data.gross_amount, "salgssum", signed=False)
    fee = _money(data.fee_amount, "kurtasje", signed=False)
    net_proceeds = (gross - fee).quantize(_CENT)
    if data.cost_method not in {"fifo", "snitt"}:
        raise InvalidOwnedSecurityError("beregningsmetode må være «fifo» eller «snitt»")

    active_txs = [t for t in sec.transactions if t.reversal_transaction_pk is None]
    cost_basis_sold = compute_sale_cost_basis(
        current_quantity=sec.quantity,
        current_acquisition_cost=sec.acquisition_cost,
        sold_quantity=sold_qty,
        active_transactions=active_txs,
        cost_method=data.cost_method,
    )
    current_adj = (sec.book_value_adjustment or ZERO).quantize(_CENT)
    if sold_qty == sec.quantity:
        adj_released = current_adj
    elif current_adj != ZERO:
        with localcontext() as ctx:
            ctx.prec = 38
            adj_released = (current_adj * sold_qty / sec.quantity).quantize(
                _CENT, rounding=ROUND_HALF_UP
            )
    else:
        adj_released = ZERO

    # Keep adj_released aligned with book_value_sold so partial FIFO sales after
    # a write-down never clamp GL 1810 credit to 0 while releasing an unclamped
    # adjustment (nor leave remaining book value negative), preventing GL drift.
    remaining_cost = max(ZERO, (sec.acquisition_cost - cost_basis_sold).quantize(_CENT))
    total_book_before = (sec.acquisition_cost + current_adj).quantize(_CENT)
    if total_book_before >= ZERO and adj_released > remaining_cost + current_adj:
        adj_released = (remaining_cost + current_adj).quantize(_CENT)
    if cost_basis_sold + adj_released < ZERO:
        adj_released = (-cost_basis_sold).quantize(_CENT)

    book_value_sold = (cost_basis_sold + adj_released).quantize(_CENT)

    if net_proceeds == ZERO and book_value_sold == ZERO:
        raise InvalidOwnedSecurityError(
            "salget har både 0,00 kr i netto salgssum og 0,00 kr i bokført verdi og gir "
            "ingen regnskapsføring"
        )

    accounting_gain_loss = (net_proceeds - book_value_sold).quantize(_CENT)
    tax_realized_gain_loss = (net_proceeds - cost_basis_sold).quantize(_CENT)
    if (
        abs(accounting_gain_loss) > MAX_MONEY
        or abs(sec.realized_gain_loss + tax_realized_gain_loss) > MAX_MONEY
    ):
        raise InvalidOwnedSecurityError("beløpet er for stort")
    ppu = _checked_unit_price(gross, sold_qty)

    financial_year = await ledger_service.ensure_financial_year(
        db, company, data.event_date.year, on=data.event_date
    )
    asset_acc = await _resolve_security_asset_account(
        db, company=company, account_code=sec.account_code
    )
    payment_acc = await _resolve_payment_account(
        db,
        company=company,
        payment_account=data.payment_account or sec.broker_account_number,
    )

    is_share_like = sec.security_type in _SHARE_LIKE_TYPES
    counter_account_no: str | None = None
    lines: list[TransactionLine] = []

    if net_proceeds > ZERO:
        lines.append(
            TransactionLine(
                account=payment_acc,
                description=f"Salgsvederlag {sec.name}"[:255],
                debit=net_proceeds,
                credit=ZERO,
            )
        )
    elif net_proceeds < ZERO:
        lines.append(
            TransactionLine(
                account=payment_acc,
                description=f"Kurtasje ved salg {sec.name}"[:255],
                debit=ZERO,
                credit=-net_proceeds,
            )
        )

    if book_value_sold > ZERO:
        lines.append(
            TransactionLine(
                account=asset_acc,
                description=f"Avgang bokført verdi {sec.name}"[:255],
                debit=ZERO,
                credit=book_value_sold,
            )
        )

    if accounting_gain_loss > ZERO:
        gain_no = SECURITY_GAIN_ACCOUNT if is_share_like else OTHER_FINANCE_INCOME_ACCOUNT
        gain_acc = await _resolve_pnl_account(
            db, company=company, account_number=gain_no, expected_type=AccountType.INNTEKT
        )
        counter_account_no = gain_acc.account_number
        lines.append(
            TransactionLine(
                account=gain_acc,
                description=f"Gevinst ved salg av {sec.name}"[:255],
                debit=ZERO,
                credit=accounting_gain_loss,
            )
        )
    elif accounting_gain_loss < ZERO:
        loss_no = SECURITY_LOSS_ACCOUNT if is_share_like else OTHER_FINANCE_COST_ACCOUNT
        loss_acc = await _resolve_pnl_account(
            db, company=company, account_number=loss_no, expected_type=AccountType.KOSTNAD
        )
        counter_account_no = loss_acc.account_number
        lines.append(
            TransactionLine(
                account=loss_acc,
                description=f"Tap ved salg av {sec.name}"[:255],
                debit=-accounting_gain_loss,
                credit=ZERO,
            )
        )

    journal = await _verd_journal(db, company)
    note = _clean_note(data.note)
    desc = f"Salg av {sec.name} ({sold_qty.normalize()} stk)"
    if note:
        desc = f"{desc} - {note}"

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=data.event_date.month,
        transaction_date=data.event_date,
        gl_posting_date=data.event_date,
        description=desc[:255],
        voucher_type=VERDIPAPIR_SELL_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = _numbered_lines(lines)
    posting.post(tx)
    db.add(tx)
    await db.flush()

    event = SecurityTransaction(
        company_id=company.id,
        security_id=sec.id,
        event_type=SecurityEventType.SALG.value,
        event_date=data.event_date,
        quantity=sold_qty,
        price_per_unit=ppu,
        gross_amount=gross,
        fee_amount=fee,
        withholding_tax=ZERO,
        cost_basis_delta=-cost_basis_sold,
        book_value_adjustment_delta=-adj_released,
        realized_gain_loss=tax_realized_gain_loss,
        payment_account_number=payment_acc.account_number,
        counter_account_number=counter_account_no,
        transaction_pk=tx.id,
        note=note,
        created_by_user_id=created_by_user_id,
    )
    db.add(event)

    sec.quantity = (sec.quantity - sold_qty).quantize(_QTY_QUANT)
    sec.acquisition_cost = max(ZERO, (sec.acquisition_cost - cost_basis_sold).quantize(_CENT))
    sec.book_value_adjustment = (current_adj - adj_released).quantize(_CENT)
    sec.realized_gain_loss = (sec.realized_gain_loss + tax_realized_gain_loss).quantize(_CENT)
    if sec.quantity == _ZERO_QTY:
        sec.disposed_on = data.event_date
    sec.updated_at = utc_now()
    await db.flush()
    refreshed = await get_security(db, company=company, security_id=sec.id, populate_existing=True)
    return refreshed, event, tx


async def record_security_dividend(
    db: AsyncSession,
    *,
    company: Company,
    security_id: int,
    data: SecurityDividendInput,
    created_by_user_id: int | None = None,
) -> tuple[OwnedSecurity, SecurityTransaction, Transaction]:
    """Post a received dividend or bond interest distribution into VERD.

    Debits bank/broker for net received (gross - foreign withholding tax),
    optionally debits 8179 for foreign withholding tax (kildeskatt), and
    credits 8090 (dividend) or 8050 (interest) for the gross amount.
    """
    company = await _lock_open_company(db, company)
    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
    gross = _positive_money(data.gross_amount, "brutto utbytte")
    if sec.dividends_received + gross > MAX_MONEY:
        raise InvalidOwnedSecurityError("beløpet er for stort")
    wht = _money(data.withholding_tax, "kildeskatt", signed=False)
    if wht >= gross:
        raise InvalidOwnedSecurityError("kildeskatt må være lavere enn brutto utbytte")
    net_received = (gross - wht).quantize(_CENT)

    financial_year = await ledger_service.ensure_financial_year(
        db, company, data.event_date.year, on=data.event_date
    )
    payment_acc = await _resolve_payment_account(
        db,
        company=company,
        payment_account=data.payment_account or sec.broker_account_number,
    )
    default_income = (
        INTEREST_INCOME_ACCOUNT
        if sec.security_type in _BOND_LIKE_TYPES
        else DIVIDEND_INCOME_ACCOUNT
    )
    income_acc = await _resolve_pnl_account(
        db,
        company=company,
        account_number=data.income_account or default_income,
        expected_type=AccountType.INNTEKT,
    )

    lines: list[TransactionLine] = [
        TransactionLine(
            account=payment_acc,
            description=f"Mottatt utbytte fra {sec.name}"[:255],
            debit=net_received,
            credit=ZERO,
        )
    ]
    if wht > ZERO:
        wht_acc = await _resolve_pnl_account(
            db,
            company=company,
            account_number=OTHER_FINANCE_COST_ACCOUNT,
            expected_type=AccountType.KOSTNAD,
        )
        lines.append(
            TransactionLine(
                account=wht_acc,
                description=f"Utenlandsk kildeskatt på utbytte ({sec.name})"[:255],
                debit=wht,
                credit=ZERO,
            )
        )
    lines.append(
        TransactionLine(
            account=income_acc,
            description=f"Utbytte fra {sec.name}"[:255],
            debit=ZERO,
            credit=gross,
        )
    )

    journal = await _verd_journal(db, company)
    note = _clean_note(data.note)
    desc = f"Utbytte fra {sec.name}"
    if note:
        desc = f"{desc} - {note}"

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=data.event_date.month,
        transaction_date=data.event_date,
        gl_posting_date=data.event_date,
        description=desc[:255],
        voucher_type=VERDIPAPIR_DIVIDEND_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = _numbered_lines(lines)
    posting.post(tx)
    db.add(tx)
    await db.flush()

    event = SecurityTransaction(
        company_id=company.id,
        security_id=sec.id,
        event_type=SecurityEventType.UTBYTTE.value,
        event_date=data.event_date,
        quantity=_ZERO_QTY,
        price_per_unit=None,
        gross_amount=gross,
        fee_amount=ZERO,
        withholding_tax=wht,
        cost_basis_delta=ZERO,
        book_value_adjustment_delta=ZERO,
        realized_gain_loss=ZERO,
        payment_account_number=payment_acc.account_number,
        counter_account_number=income_acc.account_number,
        transaction_pk=tx.id,
        note=note,
        created_by_user_id=created_by_user_id,
    )
    db.add(event)

    sec.dividends_received = (sec.dividends_received + gross).quantize(_CENT)
    sec.updated_at = utc_now()
    await db.flush()
    refreshed = await get_security(db, company=company, security_id=sec.id, populate_existing=True)
    return refreshed, event, tx


async def record_security_valuation(
    db: AsyncSession,
    *,
    company: Company,
    security_id: int,
    data: SecurityValuationInput,
    created_by_user_id: int | None = None,
) -> tuple[OwnedSecurity, SecurityTransaction, Transaction]:
    """Post a year-end fair-value adjustment or write-down (nedskrivning / verdiendring).

    Keeps tax acquisition cost (``acquisition_cost``) untouched while updating
    accounting ``book_value_adjustment``. Fixed financial assets (``13xx``)
    follow the historical cost ceiling (regnskapsloven § 5-3); market-based
    current securities (``18xx``) may adjust both below and above cost (§ 5-8).
    """
    company = await _lock_open_company(db, company)
    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
    if sec.quantity <= _ZERO_QTY:
        raise InvalidOwnedSecurityError(
            "kan ikke bokføre verdiendring når beholdningen er 0 andeler"
        )
    new_val = _money(data.new_book_value, "ny bokført verdi", signed=False)
    current_book = sec.book_value
    delta = (new_val - current_book).quantize(_CENT)
    if delta == ZERO:
        raise InvalidOwnedSecurityError(
            "ny bokført verdi er lik nåværende bokført verdi: ingen verdiendring å bokføre"
        )
    if sec.account_code.startswith("13") and new_val > sec.acquisition_cost:
        raise InvalidOwnedSecurityError(
            "finansielle anleggsmidler (13xx) kan ikke oppskrives over historisk kostpris "
            "(regnskapsloven § 5-3). Bruk 1810 for markedsbaserte aksjer vurdert til virkelig verdi"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, data.event_date.year, on=data.event_date
    )
    asset_acc = await _resolve_security_asset_account(
        db, company=company, account_code=sec.account_code
    )

    if delta < ZERO:
        abs_delta = -delta
        counter_no = (
            FAIR_VALUE_DECREASE_ACCOUNT
            if sec.account_code.startswith("18")
            else FINANCIAL_WRITEDOWN_ACCOUNT
        )
        counter_acc = await _resolve_pnl_account(
            db, company=company, account_number=counter_no, expected_type=AccountType.KOSTNAD
        )
        lines = [
            TransactionLine(
                account=counter_acc,
                description=f"Nedskrivning / verdireduksjon {sec.name}"[:255],
                debit=abs_delta,
                credit=ZERO,
            ),
            TransactionLine(
                account=asset_acc,
                description=f"Verdijustering {sec.name}"[:255],
                debit=ZERO,
                credit=abs_delta,
            ),
        ]
        verb = "Nedskrivning"
    else:
        counter_acc = await _resolve_pnl_account(
            db,
            company=company,
            account_number=FAIR_VALUE_INCREASE_ACCOUNT,
            expected_type=AccountType.INNTEKT,
        )
        lines = [
            TransactionLine(
                account=asset_acc,
                description=f"Verdiøkning {sec.name}"[:255],
                debit=delta,
                credit=ZERO,
            ),
            TransactionLine(
                account=counter_acc,
                description=f"Verdiøkning / reversert nedskrivning {sec.name}"[:255],
                debit=ZERO,
                credit=delta,
            ),
        ]
        verb = "Verdiøkning"

    journal = await _verd_journal(db, company)
    note = _clean_note(data.note)
    desc = f"{verb} {sec.name} (ny bokført verdi {new_val:.2f} kr)"
    if note:
        desc = f"{desc} - {note}"

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=data.event_date.month,
        transaction_date=data.event_date,
        gl_posting_date=data.event_date,
        description=desc[:255],
        voucher_type=VERDIPAPIR_VALUATION_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = _numbered_lines(lines)
    posting.post(tx)
    db.add(tx)
    await db.flush()

    event = SecurityTransaction(
        company_id=company.id,
        security_id=sec.id,
        event_type=SecurityEventType.VERDIENDRING.value,
        event_date=data.event_date,
        quantity=_ZERO_QTY,
        price_per_unit=None,
        gross_amount=delta,
        fee_amount=ZERO,
        withholding_tax=ZERO,
        cost_basis_delta=ZERO,
        book_value_adjustment_delta=delta,
        realized_gain_loss=ZERO,
        payment_account_number=None,
        counter_account_number=counter_acc.account_number,
        transaction_pk=tx.id,
        note=note,
        created_by_user_id=created_by_user_id,
    )
    db.add(event)

    sec.book_value_adjustment = ((sec.book_value_adjustment or ZERO) + delta).quantize(_CENT)
    sec.updated_at = utc_now()
    await db.flush()
    refreshed = await get_security(db, company=company, security_id=sec.id, populate_existing=True)
    return refreshed, event, tx


def _kjop_consumed_by_fifo_sale(sec: OwnedSecurity, target_buy_id: int) -> bool:
    """Return True when any standing ``SALG`` has consumed shares from ``target_buy_id``."""
    active = [t for t in sec.transactions if t.reversal_transaction_pk is None]
    buys = [
        t for t in active if t.event_type == SecurityEventType.KJOP.value and t.quantity > _ZERO_QTY
    ]
    sells = [
        t for t in active if t.event_type == SecurityEventType.SALG.value and t.quantity > _ZERO_QTY
    ]
    if not sells:
        return False
    total_bought_qty = sum((t.quantity for t in buys), _ZERO_QTY)
    total_sold_qty = sum((t.quantity for t in sells), _ZERO_QTY)
    opening_qty = (sec.quantity + total_sold_qty - total_bought_qty).quantize(_QTY_QUANT)
    if opening_qty < _ZERO_QTY:
        return True
    lots: deque[list[int | Decimal]] = deque()
    if opening_qty > _ZERO_QTY:
        lots.append([-1, opening_qty])
    timeline = sorted(
        [*buys, *sells],
        key=lambda t: (
            t.event_date,
            0 if t.event_type == SecurityEventType.KJOP.value else 1,
            t.id,
        ),
    )
    for tx in timeline:
        if tx.event_type == SecurityEventType.KJOP.value:
            lots.append([tx.id, tx.quantity])
        else:
            to_consume = tx.quantity
            while to_consume > _ZERO_QTY and lots:
                lot_id = lots[0][0]
                lot_qty = lots[0][1]
                assert isinstance(lot_qty, Decimal)  # noqa: S101
                take = min(lot_qty, to_consume)
                if lot_id == target_buy_id and take > _ZERO_QTY:
                    return True
                if take == lot_qty:
                    lots.popleft()
                else:
                    lots[0][1] = lot_qty - take
                to_consume -= take
    return False


async def reverse_security_transaction(
    db: AsyncSession,
    *,
    company: Company,
    event_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[OwnedSecurity, SecurityTransaction, Transaction]:
    """Reverse one posted security event with a written reason and restore position safely."""
    # Lock Company first (canonical lock order: Company -> OwnedSecurity ->
    # SecurityTransaction -> FinancialYear -> Journal) and reject out-of-range IDs.
    if not _is_valid_pg_int32(event_id):
        raise SecurityTransactionNotFoundError("finner ikke verdipapirhendelsen")
    company = await _lock_open_company(db, company)
    security_id = await db.scalar(
        select(SecurityTransaction.security_id).where(
            SecurityTransaction.id == event_id,
            SecurityTransaction.company_id == company.id,
        )
    )
    if security_id is None:
        raise SecurityTransactionNotFoundError("finner ikke verdipapirhendelsen")
    cleaned = _check_explanation(explanation)

    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
    event = await db.scalar(
        select(SecurityTransaction)
        .where(
            SecurityTransaction.id == event_id,
            SecurityTransaction.company_id == company.id,
            SecurityTransaction.security_id == sec.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if event is None:
        raise SecurityTransactionNotFoundError("finner ikke verdipapirhendelsen")
    if event.transaction_pk is None or event.reversal_transaction_pk is not None:
        raise SecurityStateError("hendelsen er allerede reversert eller har ikke noe bilag")

    # Guard position integrity before writing any reversal voucher.
    if event.event_type == SecurityEventType.KJOP.value:
        next_qty = sec.quantity - event.quantity
        next_cost = sec.acquisition_cost - event.cost_basis_delta
        current_adj = sec.book_value_adjustment or ZERO
        # Block reversing a buy when any later standing sale exists (covers both
        # FIFO consumption and weighted-average "snitt" sales whose cost basis
        # drew proportionally from every lot held at the time of the sale).
        has_later_sale = any(
            tx.event_type == SecurityEventType.SALG.value
            and tx.reversal_transaction_pk is None
            and tx.id > event.id
            for tx in sec.transactions
        )
        if (
            next_qty < _ZERO_QTY
            or next_cost < ZERO
            or (next_qty == _ZERO_QTY and next_cost != ZERO)
            or _kjop_consumed_by_fifo_sale(sec, event.id)
            or has_later_sale
        ):
            raise SecurityStateError(
                "kan ikke reversere kjøpet før salg som bruker disse andelene er reversert"
            )
        if next_cost + current_adj < ZERO or (next_qty == _ZERO_QTY and current_adj != ZERO):
            raise SecurityStateError(
                "kan ikke reversere kjøpet mens det finnes verdiendringer på beholdningen. "
                "Reverser verdiendringen først"
            )
    elif event.event_type == SecurityEventType.VERDIENDRING.value:
        if sec.quantity <= _ZERO_QTY:
            raise SecurityStateError(
                "kan ikke reversere verdiendringen når beholdningen er 0 andeler. "
                "Reverser salget først"
            )
        # Sales release book_value_adjustment in execution (id) order, so even a
        # backdated sale recorded after this valuation (tx.id > event.id) has
        # already consumed part of this valuation adjustment.
        later_sale_released_adj = any(
            tx.event_type == SecurityEventType.SALG.value
            and tx.reversal_transaction_pk is None
            and tx.book_value_adjustment_delta != ZERO
            and (tx.id > event.id or (tx.event_date, tx.id) > (event.event_date, event.id))
            for tx in sec.transactions
        )
        if later_sale_released_adj:
            raise SecurityStateError(
                "kan ikke reversere verdiendringen før etterfølgende salg som har brukt "
                "verdiendringen er reversert"
            )
        next_adj = (sec.book_value_adjustment or ZERO) - event.book_value_adjustment_delta
        if sec.acquisition_cost + next_adj < ZERO:
            raise SecurityStateError(
                "kan ikke reversere verdiendringen fordi bokført verdi da blir negativ"
            )
        if sec.account_code.startswith("13") and next_adj > ZERO:
            raise SecurityStateError(
                "kan ikke reversere verdiendringen fordi finansielle anleggsmidler (13xx) "
                "ikke kan oppskrives over historisk kostpris (regnskapsloven § 5-3)"
            )
    elif event.event_type == SecurityEventType.SALG.value:
        # Subsequent sales computed their FIFO/average cost basis after this sale;
        # reversing an earlier sale out of order corrupts remaining lot cost basis.
        has_later_sale = any(
            tx.id != event.id
            and tx.event_type == SecurityEventType.SALG.value
            and tx.reversal_transaction_pk is None
            and tx.id > event.id
            for tx in sec.transactions
        )
        if has_later_sale:
            raise SecurityStateError(
                "kan ikke reversere et tidligere salg før senere salg på samme verdipapir er "
                "reversert"
            )
        if sec.quantity + event.quantity > MAX_QTY:
            raise InvalidOwnedSecurityError("antallet er for stort")
        restored_cost = sec.acquisition_cost - event.cost_basis_delta
        restored_adj = (sec.book_value_adjustment or ZERO) - event.book_value_adjustment_delta
        if (
            restored_cost > MAX_MONEY
            or restored_cost + restored_adj > MAX_MONEY
            or abs(sec.realized_gain_loss - event.realized_gain_loss) > MAX_MONEY
        ):
            raise InvalidOwnedSecurityError("beløpet er for stort")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=event.transaction_pk
    )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, financial_year.year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=f"Reversering av {original.transaction_id}: {original.description}"[:255],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = reversed_by_user_id
    posting.post(reversal)
    db.add(reversal)
    try:
        await db.flush()
    except IntegrityError as error:
        raise SecurityStateError(
            "hendelsen ble allerede reversert i en annen forespørsel"
        ) from error
    await _write_explanation(db, company, reversal, cleaned)

    event.reversal_transaction_pk = reversal.id

    if event.event_type == SecurityEventType.KJOP.value:
        sec.quantity = (sec.quantity - event.quantity).quantize(_QTY_QUANT)
        sec.acquisition_cost = max(
            ZERO, (sec.acquisition_cost - event.cost_basis_delta).quantize(_CENT)
        )
        remaining_buys = [
            tx
            for tx in sec.transactions
            if tx.id != event.id
            and tx.event_type == SecurityEventType.KJOP.value
            and tx.reversal_transaction_pk is None
        ]
        if sec.quantity <= _ZERO_QTY:
            sec.acquired_on = None
        elif remaining_buys:
            earliest_buy = min(tx.event_date for tx in remaining_buys)
            if sec.acquired_on is None or sec.acquired_on == event.event_date:
                sec.acquired_on = earliest_buy
        elif sec.acquired_on == event.event_date:
            sec.acquired_on = None
    elif event.event_type == SecurityEventType.SALG.value:
        sec.quantity = (sec.quantity + event.quantity).quantize(_QTY_QUANT)
        sec.acquisition_cost = (sec.acquisition_cost - event.cost_basis_delta).quantize(_CENT)
        sec.book_value_adjustment = (
            (sec.book_value_adjustment or ZERO) - event.book_value_adjustment_delta
        ).quantize(_CENT)
        sec.realized_gain_loss = (sec.realized_gain_loss - event.realized_gain_loss).quantize(_CENT)
        if sec.quantity > _ZERO_QTY:
            sec.disposed_on = None
    elif event.event_type == SecurityEventType.UTBYTTE.value:
        sec.dividends_received = max(
            ZERO, (sec.dividends_received - event.gross_amount).quantize(_CENT)
        )
    elif event.event_type == SecurityEventType.VERDIENDRING.value:
        sec.book_value_adjustment = (
            (sec.book_value_adjustment or ZERO) - event.book_value_adjustment_delta
        ).quantize(_CENT)

    sec.updated_at = utc_now()
    await db.flush()
    refreshed = await get_security(db, company=company, security_id=sec.id, populate_existing=True)
    return refreshed, event, reversal
