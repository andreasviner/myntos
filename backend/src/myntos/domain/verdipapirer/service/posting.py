"""Immutable ledger posting and audit-trail reversals for securities and broker transfers.

Every operation posts a balanced double-entry voucher in the company's ``VERD``
journal using exact ``Decimal`` arithmetic, enforces open financial years and
monthly period locks, and can only be undone by posting a linked reversal
voucher with a written explanation (bokføringsloven § 13).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_FEE_ACCOUNT,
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
    VERDIPAPIR_JOURNAL_ID,
    VERDIPAPIR_SELL_VOUCHER_TYPE,
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
    VERDIPAPIR_VALUATION_VOUCHER_TYPE,
)
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import (
    AccountType,
    Company,
    Journal,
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
    MAX_NOTE,
    ZERO,
    AccountTransferInput,
    SecurityDividendInput,
    SecurityPurchaseInput,
    SecuritySaleInput,
    SecurityValuationInput,
    _check_explanation,
    _check_qty,
    _ensure_known_active_account,
    _money,
    _positive_money,
    _resolve_payment_account,
    _resolve_pnl_account,
    _resolve_security_asset_account,
    _verd_journal,
)
from .crud import get_security
from .tax import compute_sale_cost_basis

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


def _numbered_lines(lines: list[TransactionLine]) -> list[TransactionLine]:
    for idx, line in enumerate(lines, start=1):
        line.record_id = str(idx)
    return lines


def _clean_note(note: str | None) -> str | None:
    return (note or "").strip()[:MAX_NOTE] or None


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
    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
    qty = _check_qty(data.quantity, positive=True)
    gross = _positive_money(data.gross_amount, "kjøpesum")
    fee = _money(data.fee_amount, "kurtasje", signed=False)
    total_cost = (gross + fee).quantize(_CENT)
    ppu = (gross / qty).quantize(_QTY_QUANT, rounding=ROUND_HALF_UP)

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

    sec.quantity = (sec.quantity + qty).quantize(_QTY_QUANT)
    sec.acquisition_cost = (sec.acquisition_cost + total_cost).quantize(_CENT)
    if sec.acquired_on is None or data.event_date < sec.acquired_on:
        sec.acquired_on = data.event_date
    sec.disposed_on = None
    if sec.broker_account_number is None and payment_acc.account_number != "1920":
        sec.broker_account_number = payment_acc.account_number
    sec.updated_at = utc_now()
    await db.flush()
    refreshed = await get_security(db, company=company, security_id=sec.id)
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
        adj_released = (current_adj * sold_qty / sec.quantity).quantize(
            _CENT, rounding=ROUND_HALF_UP
        )
    else:
        adj_released = ZERO

    book_value_sold = (cost_basis_sold + adj_released).quantize(_CENT)
    if book_value_sold < ZERO:
        book_value_sold = ZERO

    if net_proceeds == ZERO and book_value_sold == ZERO:
        raise InvalidOwnedSecurityError(
            "salget har både 0,00 kr i netto salgssum og 0,00 kr i bokført verdi og gir "
            "ingen regnskapsføring"
        )

    accounting_gain_loss = (net_proceeds - book_value_sold).quantize(_CENT)
    tax_realized_gain_loss = (net_proceeds - cost_basis_sold).quantize(_CENT)
    ppu = (gross / sold_qty).quantize(_QTY_QUANT, rounding=ROUND_HALF_UP)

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
    refreshed = await get_security(db, company=company, security_id=sec.id)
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
    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
    gross = _positive_money(data.gross_amount, "brutto utbytte")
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
    refreshed = await get_security(db, company=company, security_id=sec.id)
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
    sec = await get_security(db, company=company, security_id=security_id, for_update=True)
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
    refreshed = await get_security(db, company=company, security_id=sec.id)
    return refreshed, event, tx


async def reverse_security_transaction(
    db: AsyncSession,
    *,
    company: Company,
    event_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[OwnedSecurity, SecurityTransaction, Transaction]:
    """Reverse one posted security event with a written reason and restore position safely."""
    event = await db.scalar(
        select(SecurityTransaction)
        .where(
            SecurityTransaction.id == event_id,
            SecurityTransaction.company_id == company.id,
        )
        .with_for_update()
    )
    if event is None:
        raise SecurityTransactionNotFoundError("finner ikke verdipapirhendelsen")
    cleaned = _check_explanation(explanation)
    if event.transaction_pk is None or event.reversal_transaction_pk is not None:
        raise SecurityStateError("hendelsen er allerede reversert eller har ikke noe bilag")

    sec = await get_security(db, company=company, security_id=event.security_id, for_update=True)

    # Guard position integrity before writing any reversal voucher.
    if event.event_type == SecurityEventType.KJOP.value:
        next_qty = sec.quantity - event.quantity
        next_cost = sec.acquisition_cost - event.cost_basis_delta
        current_adj = sec.book_value_adjustment or ZERO
        if next_qty < _ZERO_QTY or next_cost < ZERO:
            raise SecurityStateError(
                "kan ikke reversere kjøpet før salg som bruker disse andelene er reversert"
            )
        if next_cost + current_adj < ZERO or (next_qty == _ZERO_QTY and current_adj != ZERO):
            raise SecurityStateError(
                "kan ikke reversere kjøpet mens det finnes verdiendringer på beholdningen. "
                "Reverser verdiendringen først"
            )
    elif event.event_type == SecurityEventType.VERDIENDRING.value:
        next_adj = (sec.book_value_adjustment or ZERO) - event.book_value_adjustment_delta
        if sec.acquisition_cost + next_adj < ZERO:
            raise SecurityStateError(
                "kan ikke reversere verdiendringen fordi bokført verdi da blir negativ"
            )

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
    refreshed = await get_security(db, company=company, security_id=sec.id)
    return refreshed, event, reversal


# --- Inter-account transfers (e.g. 1920 Bank <-> 1960 Nordnet) --------------------


async def record_account_transfer(
    db: AsyncSession,
    *,
    company: Company,
    data: AccountTransferInput,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post an internal transfer between two bank/broker accounts (e.g. Dr 1960 / Cr 1920)."""
    amount = _positive_money(data.amount, "overføringsbeløp")
    fee = _money(data.fee_amount, "overføringsgebyr", signed=False)
    from_acc = await _resolve_payment_account(
        db, company=company, payment_account=data.from_account
    )
    to_acc = await _resolve_payment_account(db, company=company, payment_account=data.to_account)
    if from_acc.account_number == to_acc.account_number:
        raise InvalidOwnedSecurityError("fra-konto og til-konto må være to ulike kontoer")

    financial_year = await ledger_service.ensure_financial_year(
        db, company, data.occurred_on.year, on=data.occurred_on
    )
    journal = await _verd_journal(db, company)
    custom_desc = (data.description or "").strip()
    desc = custom_desc or (
        f"Overføring fra {from_acc.account_number} {from_acc.description} "
        f"til {to_acc.account_number} {to_acc.description}"
    )

    lines: list[TransactionLine] = [
        TransactionLine(
            account=to_acc,
            description=f"Innskudd fra {from_acc.account_number}"[:255],
            debit=amount,
            credit=ZERO,
        ),
        TransactionLine(
            account=from_acc,
            description=f"Overført til {to_acc.account_number}"[:255],
            debit=ZERO,
            credit=(amount + fee).quantize(_CENT),
        ),
    ]
    if fee > ZERO:
        fee_acc = await _ensure_known_active_account(db, company=company, number=BANK_FEE_ACCOUNT)
        lines.insert(
            1,
            TransactionLine(
                account=fee_acc,
                description=(
                    f"Gebyr overføring {from_acc.account_number} -> {to_acc.account_number}"
                )[:255],
                debit=fee,
                credit=ZERO,
            ),
        )

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=data.occurred_on.month,
        transaction_date=data.occurred_on,
        gl_posting_date=data.occurred_on,
        description=desc[:255],
        voucher_type=VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = _numbered_lines(lines)
    posting.post(tx)
    db.add(tx)
    await db.flush()
    return tx


async def reverse_account_transfer(
    db: AsyncSession,
    *,
    company: Company,
    voucher_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> Transaction:
    """Reverse a posted VERD inter-account transfer voucher with a written explanation."""
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    # Lock the original voucher row to serialize concurrent reversal clicks.
    await db.scalar(select(Transaction.id).where(Transaction.id == original.id).with_for_update())
    journal_code = await db.scalar(
        select(Journal.journal_id).where(Journal.id == original.journal_id)
    )
    if (
        journal_code != VERDIPAPIR_JOURNAL_ID
        or original.voucher_type != VERDIPAPIR_TRANSFER_VOUCHER_TYPE
    ):
        raise SecurityTransactionNotFoundError(
            "finner ikke kontooverføringen i verdipapirjournalen"
        )
    cleaned = _check_explanation(explanation)
    if original.reverses_transaction_pk is not None:
        raise SecurityStateError("et reverseringsbilag kan ikke reverseres på nytt")
    already = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already is not None:
        raise SecurityStateError("overføringen er allerede reversert")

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
            "overføringen ble allerede reversert i en annen forespørsel"
        ) from error
    await _write_explanation(db, company, reversal, cleaned)
    return reversal
