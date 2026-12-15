"""Recording invoice payments, credit-note refunds, supplier payments, and payouts."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import kontoplan, parties, posting
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    CUSTOMER_ADVANCE_ACCOUNT,
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    INVOICE_PAYMENT_VOUCHER_TYPE,
    NO_VAT_CODE,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    SUPPLIER_PAYMENT_VOUCHER_TYPE,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InactiveAccountError,
    InvalidAccountNumberError,
    InvalidAmountError,
)
from myntos.domain.ledger.models import Company, Transaction, TransactionLine

from ._common import ZERO, PaymentMethod
from .allocation import (
    _accounts_by_number,
    _cash_journal,
    _check_gross,
    _next_voucher_number,
    _numbered,
    _resolve_tax_code,
)
from .financial_years import ensure_financial_year


async def record_invoice_payment(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    party_pk: int | None,
    occurred_on: date,
    amount: Decimal,
    description: str,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    settled_receivable_nok: Decimal | None = None,
    overpayment_nok: Decimal = ZERO,
    fx_gain_loss_nok: Decimal = ZERO,
    currency_code: str = "NOK",
    currency_amount: Decimal | None = None,
    exchange_rate: Decimal | None = None,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post a customer's payment of an issued invoice: money in, 1500 down.

    No VAT lines: VAT was the invoice's on the day it was issued. The 1500 line
    carries the customer and ``settles_document_pk``, which is what the invoice
    reads its payments off.

    When settling a foreign-currency invoice, ``amount`` is the actual NOK
    received in the bank, ``settled_receivable_nok`` is the carrying NOK
    relieved on 1500, and ``fx_gain_loss_nok`` posts realized agio to 8060 (Cr)
    or disagio to 8160 (Dr), VAT-free. When the customer explicitly overpays,
    ``overpayment_nok`` is credited to 2900 Forskudd fra kunder (auto-seeded on
    demand) with the customer's ``party_id``.
    """
    paid_nok = _check_gross(amount)
    if payment_method is PaymentMethod.KREDITTKORT:
        raise InvalidAccountNumberError(
            "innbetaling av kundefaktura må føres mot bankkonto eller kontant, ikke kredittkort"
        )
    settled_nok = (
        paid_nok if settled_receivable_nok is None else _check_gross(settled_receivable_nok)
    )
    if overpayment_nok < ZERO:
        raise InvalidAmountError("overbetaling kan ikke være negativ")
    overpay = posting.quantize_money(overpayment_nok)
    fx_diff = posting.quantize_money(fx_gain_loss_nok)

    financial_year = await ensure_financial_year(db, company, occurred_on.year, on=occurred_on)
    journal = await _cash_journal(db, company)

    # Auto-seed optional accounts (2900 is in PERIODISERING_ACCOUNTS and may not
    # be seeded yet; 8060/8160 are seeded on new companies but may be missing on
    # imported charts).
    if overpay > ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=CUSTOMER_ADVANCE_ACCOUNT)
    if fx_diff > ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)
    elif fx_diff < ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)

    accounts = await _accounts_by_number(db, company)
    required = [payment_method.account_number, RECEIVABLES_ACCOUNT]
    if overpay > ZERO:
        required.append(CUSTOMER_ADVANCE_ACCOUNT)
    if fx_diff > ZERO:
        required.append(FX_GAIN_ACCOUNT)
    elif fx_diff < ZERO:
        required.append(FX_LOSS_ACCOUNT)
    for number in required:
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")

    # Through the company, like record_cash_flow, so a party id from another
    # tenant is not found rather than attached.
    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )
    text = description.strip()
    is_foreign = currency_code != "NOK" and currency_amount is not None

    lines: list[TransactionLine] = [
        TransactionLine(
            account=accounts[payment_method.account_number],
            description=text,
            debit=paid_nok,
            credit=ZERO,
        ),
        TransactionLine(
            account=accounts[RECEIVABLES_ACCOUNT],
            party=party,
            description=text,
            debit=ZERO,
            credit=settled_nok,
            settles_document_pk=document_pk,
            currency_code=currency_code if is_foreign else "NOK",
            currency_amount=currency_amount if is_foreign else None,
            exchange_rate=exchange_rate if is_foreign else None,
        ),
    ]
    if overpay > ZERO:
        lines.append(
            TransactionLine(
                account=accounts[CUSTOMER_ADVANCE_ACCOUNT],
                party=party,
                description=f"Forskudd fra kunde (overbetaling), {text}"[:255],
                debit=ZERO,
                credit=overpay,
            )
        )
    if fx_diff > ZERO:
        lines.append(
            TransactionLine(
                account=accounts[FX_GAIN_ACCOUNT],
                description=f"Valutagevinst (agio), {text}"[:255],
                debit=ZERO,
                credit=fx_diff,
            )
        )
    elif fx_diff < ZERO:
        lines.append(
            TransactionLine(
                account=accounts[FX_LOSS_ACCOUNT],
                description=f"Valutatap (disagio), {text}"[:255],
                debit=-fx_diff,
                credit=ZERO,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await _next_voucher_number(db, journal.id, financial_year.year),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=text,
        voucher_type=INVOICE_PAYMENT_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = _numbered(lines)
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


async def record_credit_note_refund(
    db: AsyncSession,
    *,
    company: Company,
    credit_note_pk: int,
    party_pk: int | None,
    occurred_on: date,
    paid_nok: Decimal,
    settled_credit_nok: Decimal | None = None,
    fx_gain_loss_nok: Decimal = ZERO,
    currency_code: str = "NOK",
    currency_amount: Decimal | None = None,
    exchange_rate: Decimal | None = None,
    description: str,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post a bank/cash refund paid back to a customer against an issued credit note.

    Debits 1500 Kundefordringer (with customer ``party_id`` and
    ``settles_document_pk = credit_note_pk``) and credits 1920/1900, with
    optional realized FX gain (Cr 8060) or loss (Dr 8160) when settling a
    foreign-currency credit note.
    """
    outflow_nok = _check_gross(paid_nok)
    if payment_method is PaymentMethod.KREDITTKORT:
        raise InvalidAccountNumberError(
            "refusjon av kreditnota må føres mot bankkonto eller kontant, ikke kredittkort"
        )
    settled_nok = outflow_nok if settled_credit_nok is None else _check_gross(settled_credit_nok)
    fx_diff = posting.quantize_money(fx_gain_loss_nok)

    financial_year = await ensure_financial_year(db, company, occurred_on.year, on=occurred_on)
    journal = await _cash_journal(db, company)

    if fx_diff > ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)
    elif fx_diff < ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)

    accounts = await _accounts_by_number(db, company)
    required = [payment_method.account_number, RECEIVABLES_ACCOUNT]
    if fx_diff > ZERO:
        required.append(FX_GAIN_ACCOUNT)
    elif fx_diff < ZERO:
        required.append(FX_LOSS_ACCOUNT)
    for number in required:
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")

    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )
    text = description.strip()
    is_foreign = currency_code != "NOK" and currency_amount is not None

    lines: list[TransactionLine] = [
        TransactionLine(
            account=accounts[RECEIVABLES_ACCOUNT],
            party=party,
            description=text,
            debit=settled_nok,
            credit=ZERO,
            settles_document_pk=credit_note_pk,
            currency_code=currency_code if is_foreign else "NOK",
            currency_amount=currency_amount if is_foreign else None,
            exchange_rate=exchange_rate if is_foreign else None,
        ),
        TransactionLine(
            account=accounts[payment_method.account_number],
            description=text,
            debit=ZERO,
            credit=outflow_nok,
        ),
    ]
    if fx_diff > ZERO:
        lines.append(
            TransactionLine(
                account=accounts[FX_GAIN_ACCOUNT],
                description=f"Valutagevinst (agio), {text}"[:255],
                debit=ZERO,
                credit=fx_diff,
            )
        )
    elif fx_diff < ZERO:
        lines.append(
            TransactionLine(
                account=accounts[FX_LOSS_ACCOUNT],
                description=f"Valutatap (disagio), {text}"[:255],
                debit=-fx_diff,
                credit=ZERO,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await _next_voucher_number(db, journal.id, financial_year.year),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=text,
        voucher_type=CREDIT_NOTE_REFUND_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = _numbered(lines)
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


async def record_supplier_invoice_payment(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice_pk: int,
    party_pk: int,
    occurred_on: date,
    amount: Decimal,
    description: str,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    payment_account_number: str | None = None,
    is_credit_note: bool = False,
    settled_payable_nok: Decimal | None = None,
    fx_gain_loss_nok: Decimal = ZERO,
    currency_code: str = "NOK",
    currency_amount: Decimal | None = None,
    exchange_rate: Decimal | None = None,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post a payment of an unpaid supplier invoice (D 2400 / K 1920), or refund of a credit note.

    No VAT lines: input VAT was already booked when the supplier invoice was
    registered onto 2400. The 2400 line carries the supplier party and
    ``settles_supplier_invoice_pk`` so open payables are always derived cleanly
    from the ledger. Posted in the cash journal so it counts in cash-out totals
    and reconciles against bank statement lines.

    When settling a foreign-currency supplier invoice, ``amount`` is the actual
    NOK paid out of (or refunded into) 1920/1900, ``settled_payable_nok`` is the
    carrying NOK relieved on 2400, and ``fx_gain_loss_nok`` posts realized
    valutagevinst (Cr 8060) or valutatap (Dr 8160), VAT-free.
    """
    paid_nok = _check_gross(amount)
    settled_nok = paid_nok if settled_payable_nok is None else _check_gross(settled_payable_nok)
    fx_diff = posting.quantize_money(fx_gain_loss_nok)

    financial_year = await ensure_financial_year(db, company, occurred_on.year, on=occurred_on)
    journal = await _cash_journal(db, company)

    if fx_diff > ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)
    elif fx_diff < ZERO:
        await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)
    if payment_method is PaymentMethod.KREDITTKORT:
        await kontoplan.ensure_seeded_account(db, company=company, number=CREDIT_CARD_ACCOUNT)

    resolved_payment_number = (
        payment_account_number.strip()
        if payment_account_number and payment_account_number.strip()
        else payment_method.account_number
    )
    accounts = await _accounts_by_number(db, company)
    required = [resolved_payment_number, PAYABLES_ACCOUNT]
    if fx_diff > ZERO:
        required.append(FX_GAIN_ACCOUNT)
    elif fx_diff < ZERO:
        required.append(FX_LOSS_ACCOUNT)
    for number in required:
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
    if not accounts[resolved_payment_number].is_active:
        raise InactiveAccountError(
            f"konto {resolved_payment_number} er deaktivert. Aktiver den i kontoplanen, "
            "eller velg en annen betalingsmåte"
        )
    party = await parties.get_party(db, company=company, party_pk=party_pk)
    text = description.strip()
    is_foreign = currency_code != "NOK" and currency_amount is not None
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await _next_voucher_number(db, journal.id, financial_year.year),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=text,
        voucher_type=SUPPLIER_PAYMENT_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    if is_credit_note:
        # Supplier refunded money against a credit note: money into bank, 2400 credited.
        lines = [
            TransactionLine(
                account=accounts[resolved_payment_number],
                description=text,
                debit=paid_nok,
                credit=ZERO,
            ),
            TransactionLine(
                account=accounts[PAYABLES_ACCOUNT],
                party=party,
                description=text,
                debit=ZERO,
                credit=settled_nok,
                settles_supplier_invoice_pk=supplier_invoice_pk,
                currency_code=currency_code if is_foreign else "NOK",
                currency_amount=currency_amount if is_foreign else None,
                exchange_rate=exchange_rate if is_foreign else None,
            ),
        ]
    else:
        # Payment of a supplier invoice: 2400 debited, bank or cash credited.
        lines = [
            TransactionLine(
                account=accounts[PAYABLES_ACCOUNT],
                party=party,
                description=text,
                debit=settled_nok,
                credit=ZERO,
                settles_supplier_invoice_pk=supplier_invoice_pk,
                currency_code=currency_code if is_foreign else "NOK",
                currency_amount=currency_amount if is_foreign else None,
                exchange_rate=exchange_rate if is_foreign else None,
            ),
            TransactionLine(
                account=accounts[resolved_payment_number],
                description=text,
                debit=ZERO,
                credit=paid_nok,
            ),
        ]
    if fx_diff > ZERO:
        lines.append(
            TransactionLine(
                account=accounts[FX_GAIN_ACCOUNT],
                description=f"Valutagevinst (agio), {text}"[:255],
                debit=ZERO,
                credit=fx_diff,
            )
        )
    elif fx_diff < ZERO:
        lines.append(
            TransactionLine(
                account=accounts[FX_LOSS_ACCOUNT],
                description=f"Valutatap (disagio), {text}"[:255],
                debit=-fx_diff,
                credit=ZERO,
            )
        )
    transaction.lines = _numbered(lines)
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


async def record_liability_payout(
    db: AsyncSession,
    *,
    company: Company,
    debit_account_number: str,
    occurred_on: date,
    amount: Decimal,
    description: str,
    voucher_type: str = "lonnsutbetaling",
    payment_account_number: str | None = None,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post a VAT-free bank payout settling a short-term liability (e.g. Dr 2930 / Cr bank).

    Used when settling posted payroll net salaries (``2930``) or withholding tax
    (``2600``) from a live PSD2 payment against the company's bank GL account.
    Posted in the cash journal so it reconciles cleanly against bank statement lines
    and appears in cash-flow summaries and reversals.
    """
    gross = _check_gross(amount)
    financial_year = await ensure_financial_year(db, company, occurred_on.year, on=occurred_on)
    journal = await _cash_journal(db, company)

    if debit_account_number in {SALARY_PAYABLE_ACCOUNT, WITHHOLDING_TAX_ACCOUNT}:
        await kontoplan.ensure_seeded_account(db, company=company, number=debit_account_number)

    resolved_payment_number = (
        payment_account_number.strip()
        if payment_account_number and payment_account_number.strip()
        else BANK_ACCOUNT
    )
    accounts = await _accounts_by_number(db, company)
    for number in (debit_account_number, resolved_payment_number):
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
        if not accounts[number].is_active:
            raise InactiveAccountError(
                f"konto {number} er deaktivert. Aktiver den i kontoplanen, "
                "eller velg en annen konto"
            )

    text = description.strip() or f"Utbetaling konto {debit_account_number}"
    no_vat_tax = await _resolve_tax_code(db, company, NO_VAT_CODE)
    debit_line = TransactionLine(
        account=accounts[debit_account_number],
        description=text[:255],
        debit=gross,
        credit=ZERO,
    )
    posting.set_tax_information(
        debit_line, tax_code=no_vat_tax, rate=ZERO, basis=gross, amount=ZERO
    )
    payment_line = TransactionLine(
        account=accounts[resolved_payment_number],
        description=text[:255],
        debit=ZERO,
        credit=gross,
    )
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await _next_voucher_number(db, journal.id, financial_year.year),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=text[:255],
        voucher_type=voucher_type,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = _numbered([payment_line, debit_line])
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction
