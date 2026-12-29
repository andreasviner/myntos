"""Reallocating standing customer payments between a credited invoice and its replacement."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.totals import effective_exchange_rate, nok_restatement, totals
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    PAYMENT_REALLOCATION_VOUCHER_TYPE,
    RECEIVABLES_ACCOUNT,
    SALES_JOURNAL_DESCRIPTION,
    SALES_JOURNAL_ID,
    SALES_JOURNAL_TYPE,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InactiveAccountError,
    InvalidAmountError,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money

from .types import _DESCRIPTION_LENGTH, Settlement


async def transfer_payments_between_invoices(
    db: AsyncSession,
    *,
    company: Company,
    original: SalesDocument,
    replacement: SalesDocument,
    settlement: Settlement,
    transfer_date: date,
    user_id: int | None = None,
    now: datetime | None = None,
) -> tuple[Transaction, Decimal, Decimal]:
    """Reallocate standing customer payments from a credited invoice onto its replacement.

    Posts one balanced, immutable voucher in the ``SALG`` journal:
    - Dr 1500 Kundefordringer (``settles_document_pk = original.id``) for the
      standing carrying NOK relieved off the credited invoice.
    - Cr 1500 Kundefordringer (``settles_document_pk = replacement.id``) for the
      carrying NOK applied to the replacement invoice.
    - For foreign-currency invoices whose issue-date exchange rate changed, any
      carrying NOK difference is booked to 8060 Valutagevinst (Cr) or 8160
      Valutatap (Dr) so total P&L + realized FX equals exact cash received.

    Bank/cash accounts (1920/1900) and existing bank-statement matches stay
    untouched. Returns ``(voucher, transferred_amount, transferred_nok)``.
    """
    old_paid = quantize_money(settlement.paid)
    old_paid_nok = quantize_money(settlement.paid_nok)
    if old_paid <= ZERO or old_paid_nok <= ZERO:
        raise InvalidAmountError("det finnes ingen innbetalinger å overføre")

    is_foreign = replacement.currency_code != "NOK"
    if not is_foreign:
        new_paid_nok = old_paid_nok
    else:
        repl_tot = totals(replacement)
        repl_nok = nok_restatement(replacement, repl_tot)
        repl_rate = effective_exchange_rate(replacement) or Decimal("1")
        if old_paid >= repl_tot.payable and repl_nok is not None:
            new_paid_nok = repl_nok.payable_nok
        else:
            if repl_nok is not None and repl_nok.payable_nok <= Decimal("0.01"):
                raise InvalidAmountError(
                    f"bokført beløp i NOK på erstatningsfaktura {replacement.document_number} er "
                    "0,01 kr eller mindre og kan ikke delvis omføres i fremmed valuta"
                )
            # Preserve the 1-øre floor and 1-øre carrying-NOK reservation on
            # partial FX reallocations so tiny payments never produce a 0.00
            # credit line (PostingError) and large partial payments never
            # exhaust 1500 NOK carrying value while foreign balance remains.
            max_partial_nok = (
                repl_nok.payable_nok - Decimal("0.01") if repl_nok is not None else None
            )
            computed_nok = quantize_money(old_paid * repl_rate)
            if max_partial_nok is not None:
                computed_nok = min(computed_nok, max_partial_nok)
            if computed_nok <= ZERO:
                computed_nok = Decimal("0.01")
            new_paid_nok = computed_nok

    # Positive fx_diff means the replacement carries higher NOK on 1500 than the
    # original did -> debit 8160 (disagio) to balance Cr new_paid_nok against Dr old_paid_nok.
    # Auto-seed optional FX accounts BEFORE locking ``transfer_date.year`` so
    # ``kontoplan.create_account``'s ascending open-FinancialYear FOR SHARE locks
    # never invert after a single-year lock.
    fx_diff = new_paid_nok - old_paid_nok
    if fx_diff > ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)
    elif fx_diff < ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)

    financial_year = await ledger_service.ensure_financial_year(
        db, company, transfer_date.year, on=transfer_date
    )
    journal_stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == SALES_JOURNAL_ID
    )
    journal = await db.scalar(journal_stmt)
    if journal is None:
        try:
            async with db.begin_nested():
                journal = Journal(
                    company_id=company.id,
                    journal_id=SALES_JOURNAL_ID,
                    description=SALES_JOURNAL_DESCRIPTION,
                    journal_type=SALES_JOURNAL_TYPE,
                )
                db.add(journal)
                await db.flush()
        except IntegrityError:
            journal = await db.scalar(journal_stmt)
            assert journal is not None  # noqa: S101

    needed_numbers = {RECEIVABLES_ACCOUNT}
    if fx_diff > ZERO:
        needed_numbers.add(FX_LOSS_ACCOUNT)
    elif fx_diff < ZERO:
        needed_numbers.add(FX_GAIN_ACCOUNT)
    found_accounts = {
        acc.account_number: acc
        for acc in await db.scalars(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number.in_(needed_numbers),
            )
        )
    }
    for number in sorted(needed_numbers):
        if number not in found_accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
        if not found_accounts[number].is_active:
            raise InactiveAccountError(
                f"konto {number} er deaktivert. Aktiver den i kontoplanen før bokføring"
            )

    payment_refs = ", ".join(p.voucher_no for p in settlement.payments if p.voucher_no)
    ref_suffix = f" ({payment_refs})" if payment_refs else ""
    description = (
        f"Omføring av innbetaling fra faktura {original.document_number} til "
        f"{replacement.document_number}, {replacement.buyer_name}{ref_suffix}"
    )[:_DESCRIPTION_LENGTH]

    orig_rate = effective_exchange_rate(original) if is_foreign else None
    repl_rate_val = effective_exchange_rate(replacement) if is_foreign else None

    lines: list[TransactionLine] = [
        TransactionLine(
            account=found_accounts[RECEIVABLES_ACCOUNT],
            party_id=original.party_id,
            description=description,
            debit=old_paid_nok,
            credit=ZERO,
            settles_document_pk=original.id,
            currency_code=original.currency_code if is_foreign else "NOK",
            currency_amount=old_paid if is_foreign else None,
            exchange_rate=orig_rate,
        ),
        TransactionLine(
            account=found_accounts[RECEIVABLES_ACCOUNT],
            party_id=replacement.party_id,
            description=description,
            debit=ZERO,
            credit=new_paid_nok,
            settles_document_pk=replacement.id,
            currency_code=replacement.currency_code if is_foreign else "NOK",
            currency_amount=old_paid if is_foreign else None,
            exchange_rate=repl_rate_val,
        ),
    ]
    if fx_diff > ZERO:
        lines.append(
            TransactionLine(
                account=found_accounts[FX_LOSS_ACCOUNT],
                description=f"Valutatap ved datoendring av faktura {original.document_number}"[
                    :_DESCRIPTION_LENGTH
                ],
                debit=fx_diff,
                credit=ZERO,
            )
        )
    elif fx_diff < ZERO:
        lines.append(
            TransactionLine(
                account=found_accounts[FX_GAIN_ACCOUNT],
                description=f"Valutagevinst ved datoendring av faktura {original.document_number}"[
                    :_DESCRIPTION_LENGTH
                ],
                debit=ZERO,
                credit=-fx_diff,
            )
        )

    voucher_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year.year,
        period=transfer_date.month,
        transaction_date=transfer_date,
        gl_posting_date=transfer_date,
        description=description,
        voucher_type=PAYMENT_REALLOCATION_VOUCHER_TYPE,
        created_by_user_id=user_id,
    )
    voucher.lines = ledger_service._numbered(lines)
    posting.post(voucher, now=now)
    db.add(voucher)
    await db.flush()
    return voucher, old_paid, new_paid_nok
