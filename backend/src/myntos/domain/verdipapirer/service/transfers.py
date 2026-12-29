"""Inter-account bank/broker transfers (e.g. 1920 Bank <-> 1960 Nordnet) in journal VERD."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_FEE_ACCOUNT,
    VERDIPAPIR_JOURNAL_ID,
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
)
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import (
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

from ._common import (
    _CENT,
    MAX_MONEY,
    ZERO,
    AccountTransferInput,
    _check_explanation,
    _ensure_known_active_account,
    _is_valid_pg_int32,
    _lock_open_company,
    _money,
    _numbered_lines,
    _positive_money,
    _reject_control_chars,
    _resolve_payment_account,
    _verd_journal,
)


async def record_account_transfer(
    db: AsyncSession,
    *,
    company: Company,
    data: AccountTransferInput,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post an internal transfer between two bank/broker accounts (e.g. Dr 1960 / Cr 1920)."""
    company = await _lock_open_company(db, company)
    _reject_control_chars(data.from_account)
    _reject_control_chars(data.to_account)
    _reject_control_chars(data.description, multiline=True)
    if not (data.from_account or "").strip() or not (data.to_account or "").strip():
        raise InvalidOwnedSecurityError("fra-konto og til-konto må oppgis")
    amount = _positive_money(data.amount, "overføringsbeløp")
    fee = _money(data.fee_amount, "overføringsgebyr", signed=False)
    if amount + fee > MAX_MONEY:
        raise InvalidOwnedSecurityError("beløpet er for stort")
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
    if not _is_valid_pg_int32(voucher_id):
        raise SecurityTransactionNotFoundError(
            "finner ikke kontooverføringen i verdipapirjournalen"
        )
    company = await _lock_open_company(db, company)
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    # Lock the original voucher row after Company to match canonical lock order.
    await db.scalar(
        select(Transaction.id)
        .where(Transaction.id == original.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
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
