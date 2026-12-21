"""Core types for cash-flow payment categories."""

from __future__ import annotations

import enum
from dataclasses import dataclass


class CashFlowDirection(enum.StrEnum):
    """Which way the money moved, from the business's point of view."""

    INN = "inn"
    UT = "ut"


@dataclass(frozen=True)
class CashFlowType:
    """One selectable category of payment."""

    code: str
    label: str
    direction: CashFlowDirection
    # The account the net amount is booked to. Usually a P&L account, and a
    # balance-sheet one wherever money moves without anything being earned or
    # spent: an owner's deposit or withdrawal, a driftsmiddel bought or sold, a
    # loan drawn or repaid, a filed mva-melding settled, withheld tax paid on.
    # None of those is income or cost, and none may reach the
    # næringsspesifikasjon as either.
    account_number: str
    default_tax_code: str
    note: str
    #: The category this one reverses, when it is a refund or a kreditnota.
    #:
    #: A refund is money in that is not income: the supplier sent back what was
    #: paid, so the cost goes down and the VAT deduction on it goes back with it.
    #: A kreditnota is the mirror, money out that is not a cost: the customer got
    #: their money back, so the turnover goes down and the output VAT charged on
    #: it goes back with it.
    #:
    #: Naming the category it reverses is what lets the posting land on the same
    #: account the original did, and what ``books_as`` reads to pick 2700 over
    #: 2710. Between them that is the difference between reducing a deduction and
    #: owing tax on a sale that never happened.
    reverses: str | None = None
    #: The add-on this category belongs to, or ``None`` for the categories
    #: every business sees. ``"landbruk"`` is the only one
    #: (:mod:`myntos.domain.ledger.landbruk`): a farm's categories are offered,
    #: proposed by the model and accepted for posting only in books that have
    #: the add-on, so the catalogue a hairdresser sees is the one it always was.
    segment: str | None = None
    #: A deduction the buyer made on a settlement it wrote: money out that is
    #: neither a purchase nor a reversal of one sale, but a reduction of the
    #: sales the settlement is for (the levy on a melkeoppgjør, the
    #: bunnfradrag on produksjonstilskudd). It books as the sale's side, so
    #: VAT on it, if the settlement shows any, goes back against the output
    #: VAT on 2700. Booked as a purchase it would claim a deduction on 2710 for
    #: tax that was never charged to the farm.
    deducts_from_sale: bool = False

    @property
    def is_refund(self) -> bool:
        """Money moving back rather than money earned or spent."""
        return self.reverses is not None

    @property
    def books_as(self) -> CashFlowDirection:
        """The direction the *trade* went, which a reversal flips back.

        A refund is money in on a purchase and a kreditnota is money out on a
        sale, so on both of them ``direction`` says which way the bank moved and
        nothing about which side of the books the amount belongs to. This says
        that, and it is what picks 2700 over 2710.

        Getting it from the direction alone was right only while a sale could
        not be reversed: ``is_incoming and not is_refund`` put a kreditnota's
        VAT on 2710, which claims a deduction on a sale that was cancelled
        rather than giving back the tax that was charged on it.

        A deduction on a settlement (``deducts_from_sale``) is the sale's side
        too, for the same reason a kreditnota is.
        """
        if self.deducts_from_sale:
            return CashFlowDirection.INN
        if not self.is_refund:
            return self.direction
        return (
            CashFlowDirection.UT
            if self.direction is CashFlowDirection.INN
            else CashFlowDirection.INN
        )

    @property
    def is_income_statement(self) -> bool:
        """False for anything that lands on the balance sheet.

        Classes 1 and 2 in NS 4102 are the balance sheet and 3 upwards is the
        income statement, so both prefixes belong here. It used to test only for
        "2", which was correct while the two equity types were the only
        non-P&L categories and became wrong the moment a purchase could be
        capitalised to 1250: a driftsmiddel would have been counted as a cost in
        the very figures capitalising it is meant to keep it out of.
        """
        return not self.account_number.startswith(("1", "2"))
