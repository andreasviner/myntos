"""Shared payment/refund data models and ledger-line helpers for 1500 Kundefordringer."""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.faktura.totals import effective_exchange_rate
from myntos.domain.ledger.chart import (
    CUSTOMER_ADVANCE_ACCOUNT,
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
)
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Account, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PAYMENT_ACCOUNTS

# The day a payment or refund may be dated up to is the day in Norway. In UTC a
# payment typed in just after midnight on the day it came would look future-dated.
today_in_norway = oslo_today

# A voucher's description column is 255 characters; a long buyer name must not
# turn a payment or refund into a database error.
_DESCRIPTION_LENGTH = 255


class PaymentState(enum.StrEnum):
    """Where an issued invoice stands, read off its payments and settlements."""

    UBETALT = "ubetalt"
    DELVIS_BETALT = "delvis_betalt"
    BETALT = "betalt"
    # Cancelled by a kreditnota. Nothing is owed on it whatever was paid; what
    # was paid before the credit is owed back to the customer.
    KREDITERT = "kreditert"
    # Written off as an uncollectible bad debt (tap på fordring, 7830).
    # Account 1500 is closed; reversing the write-off voucher reopens the invoice.
    TAPSFORT = "tapsfort"


@dataclass(frozen=True)
class InvoicePayment:
    """One payment of an invoice that still stands (neither reversed nor a reversal)."""

    voucher_id: int
    voucher_no: str
    paid_on: date
    # Amount settled in the invoice's currency (NOK for NOK invoices, foreign for FX).
    amount: Decimal
    # 1920 for the bank, 1900 for cash.
    payment_account: str
    # Actual NOK received on 1920/1900.
    paid_nok: Decimal = ZERO
    # Carrying NOK relieved off 1500 Kundefordringer.
    settled_nok: Decimal = ZERO
    # Realized FX difference in NOK: > 0 = gain (Cr 8060), < 0 = loss (Dr 8160).
    fx_gain_loss: Decimal = ZERO
    # Excess NOK credited to 2900 Forskudd fra kunder when allow_overpayment=True.
    overpayment_amount: Decimal = ZERO


@dataclass(frozen=True)
class Settlement:
    """What an issued invoice has been paid, charged, written off, and what is left."""

    paid: Decimal
    outstanding: Decimal
    state: PaymentState
    payments: tuple[InvoicePayment, ...]
    reminder_charges: Decimal = ZERO
    written_off: Decimal = ZERO
    credited: Decimal = ZERO
    write_off_voucher_id: int | None = None
    write_off_voucher_no: str | None = None
    write_off_date: date | None = None
    paid_nok: Decimal = ZERO
    outstanding_nok: Decimal = ZERO
    credited_nok: Decimal = ZERO
    overpayment_total: Decimal = ZERO


@dataclass(frozen=True)
class CreditNoteRefund:
    """One standing bank/cash refund paid back to the customer on a credit note."""

    voucher_id: int
    voucher_no: str
    refunded_on: date
    # Refunded amount in the credit note's currency.
    amount: Decimal
    # 1920 for bank, 1900 for cash.
    payment_account: str
    # Actual NOK paid out from 1920/1900.
    paid_nok: Decimal = ZERO
    # Carrying NOK debited on 1500.
    settled_nok: Decimal = ZERO
    # Realized FX difference in NOK: > 0 = gain (Cr 8060), < 0 = loss (Dr 8160).
    fx_gain_loss: Decimal = ZERO


@dataclass(frozen=True)
class RefundSettlement:
    """How much of an issued credit note has been refunded to the customer."""

    refunded: Decimal
    remaining_refundable: Decimal
    refunded_nok: Decimal
    remaining_refundable_nok: Decimal
    refunds: tuple[CreditNoteRefund, ...]


@dataclass
class _VoucherBreakdown:
    payment_account: str = ""
    paid_nok: Decimal = ZERO
    fx_gain_loss: Decimal = ZERO
    overpayment_amount: Decimal = ZERO


def _is_payable_kind(document: SalesDocument) -> bool:
    return document.is_issued and not document.is_credit_note


def _is_refundable_kind(document: SalesDocument) -> bool:
    return document.is_issued and document.is_credit_note


def _signed_doc_amount(
    document: SalesDocument,
    *,
    debit: Decimal,
    credit: Decimal,
    currency_code: str | None,
    currency_amount: Decimal | None,
    credit_is_positive: bool,
) -> Decimal:
    """Resolve signed settlement amount in ``document.currency_code`` (reversal-safe)."""
    nok_signed = (credit - debit) if credit_is_positive else (debit - credit)
    if document.currency_code == "NOK":
        return nok_signed
    if currency_amount is not None and currency_code == document.currency_code:
        positive = (credit > debit) if credit_is_positive else (debit > credit)
        return currency_amount if positive else -currency_amount
    rate = effective_exchange_rate(document) or Decimal("1")
    return quantize_money(nok_signed / rate)


async def _voucher_breakdowns(
    db: AsyncSession, voucher_pks: Sequence[int]
) -> dict[int, _VoucherBreakdown]:
    """Read bank/cash account, actual NOK cash movement, FX gain/loss, and 2900 advance."""
    if not voucher_pks:
        return {}
    rows = await db.execute(
        select(
            TransactionLine.transaction_pk,
            Account.account_number,
            Account.is_bank_account,
            TransactionLine.debit,
            TransactionLine.credit,
        )
        .join(Account, Account.id == TransactionLine.account_id)
        .where(TransactionLine.transaction_pk.in_(list(voucher_pks)))
    )
    found: dict[int, _VoucherBreakdown] = {}
    for voucher_pk, account_number, is_bank_account, raw_debit, raw_credit in rows.all():
        debit = raw_debit or ZERO
        credit = raw_credit or ZERO
        entry = found.setdefault(voucher_pk, _VoucherBreakdown())
        if (
            account_number in PAYMENT_ACCOUNTS
            or is_bank_account
            or account_number.startswith("192")
        ):
            if not entry.payment_account:
                entry.payment_account = account_number
            entry.paid_nok += debit if debit > ZERO else credit
        elif account_number == FX_GAIN_ACCOUNT:
            entry.fx_gain_loss += credit - debit
        elif account_number == FX_LOSS_ACCOUNT:
            entry.fx_gain_loss -= debit - credit
        elif account_number == CUSTOMER_ADVANCE_ACCOUNT:
            entry.overpayment_amount += credit - debit
    return found


def _check_money_bounds(*values: Decimal | None) -> None:
    """Reject non-finite, extreme, or non-positive/sub-øre amounts before quantize_money()."""
    for value in values:
        if value is None:
            continue
        if not value.is_finite():
            raise InvalidAmountError("beløpet er ikke et gyldig tall")
        if value > _MAX_MONEY_AMOUNT:
            raise InvalidAmountError("beløpet er for høyt")
        if value <= ZERO or quantize_money(value) <= ZERO:
            raise InvalidAmountError("beløpet må være større enn null")


def _format_money(currency_code: str, value: Decimal) -> str:
    if currency_code == "NOK":
        return f"{_kroner(value)} kr"
    return f"{currency_code} {_kroner(value)}"
