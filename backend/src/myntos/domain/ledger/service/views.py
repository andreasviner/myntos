"""Reading posted vouchers back as cash-flow register views."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain._sql import ilike_pattern
from myntos.domain.identity.models import AgentKey, User
from myntos.domain.ledger import cashflow, dimensions
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_ACCOUNT,
    ADVANCE_TAX_VOUCHER_TYPE,
    BAD_DEBT_VOUCHER_TYPE,
    CASH_JOURNAL_ID,
    CREDIT_CARD_ACCOUNT,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    CUSTOMER_ADVANCE_ACCOUNT,
    FX_REVALUATION_VOUCHER_TYPE,
    INVOICE_PAYMENT_VOUCHER_TYPE,
    PAYABLES_ACCOUNT,
    PAYMENT_CLEARING_ACCOUNT,
    PAYMENT_REALLOCATION_VOUCHER_TYPE,
    PAYMENT_SETTLEMENT_VOUCHER_TYPE,
    PRIVATE_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
    SUPPLIER_PAYMENT_VOUCHER_TYPE,
    TAX_CODES_BY_CODE,
    TAX_PAYABLE_ACCOUNT,
    TAX_SETTLEMENT_VOUCHER_TYPE,
    Z_REPORT_VOUCHER_TYPE,
)
from myntos.domain.ledger.chart import PAYMENT_ACCOUNTS as PAYMENT_ACCOUNTS
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine

from ._common import _MAX_PG_INT32, COMPOSITE_TYPE, VAT_ACCOUNTS, ZERO
from .allocation import _voucher_query

# --- Reading the register back --------------------------------------------------


@dataclass(frozen=True)
class CashFlowPart:
    """One line of a composite entry, read back as the category it was entered as.

    ``direction`` is which way *this line* moved money, which on a settlement
    differs from the voucher's: the milk is money in, the levy deducted from it
    money out. On a reversal every line's direction flips with the amounts.
    ``gross_amount`` is what the line contributed to the bank movement: net plus
    VAT for an ordinary trade, the net alone for reverse charge (the VAT there
    is computed on top and never paid to anyone), the VAT alone for a tollpass.
    """

    type_code: str | None
    direction: CashFlowDirection
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    description: str
    #: The avdeling, prosjekt or driftsgren the line was allocated to, by id.
    dimension_value_ids: tuple[int, ...] = ()


def _record_id_sort_key(line: TransactionLine) -> tuple[int, int | str]:
    raw = (line.record_id or "").strip()
    if raw.isascii() and raw.isdigit():
        return (0, int(raw))
    return (1, raw)


def _parts(transaction: Transaction) -> tuple[CashFlowPart, ...]:
    """The trade lines of a composite voucher, in the order they were entered."""
    parts: list[CashFlowPart] = []
    for line in sorted(transaction.lines, key=_record_id_sort_key):
        if line.entry_type is None:
            continue
        amount = (line.debit or ZERO) + (line.credit or ZERO)
        vat = (line.debit_tax_amount or ZERO) + (line.credit_tax_amount or ZERO)
        code = line.tax_code.code if line.tax_code is not None else None
        seed = TAX_CODES_BY_CODE.get(code) if code is not None else None
        if seed is not None and seed.vat_only:
            net, gross = ZERO, vat
        elif seed is not None and seed.reverse_charge:
            net, gross = amount, amount
        else:
            net, gross = amount, amount + vat
        parts.append(
            CashFlowPart(
                type_code=line.entry_type,
                direction=(
                    CashFlowDirection.INN if (line.credit or ZERO) > ZERO else CashFlowDirection.UT
                ),
                gross_amount=gross,
                net_amount=net,
                vat_amount=vat,
                account_number=line.account.account_number,
                account_description=line.account.description,
                tax_code=code,
                description=line.description,
                dimension_value_ids=dimensions.allocated_ids(line),
            )
        )
    return tuple(parts)


@dataclass(frozen=True)
class CashFlowView:
    """A posted voucher read back as the cash-flow entry it was recorded as."""

    id: int
    voucher_no: str
    occurred_on: date
    direction: CashFlowDirection
    type_code: str | None
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    party_id: int | None
    party_name: str | None
    payment_account: str
    description: str
    is_reversal: bool
    reversed_by_id: int | None
    # The entry this one replaced, when it was posted as a correction. Lets the
    # register show a correction as one line instead of three.
    corrects_id: int | None
    # Who entered it. Both are ``None`` for a voucher with no recorded author
    # (see :class:`~myntos.domain.ledger.models.Transaction` on the three ways
    # that happens). The id travels alongside the name so the register can group
    # by person without matching on a string two colleagues may share.
    created_by_id: int | None
    created_by_name: str | None
    # The name of the key the author worked through, when they used one
    # (docs/agents-and-api.md rule 6): "Kari Nordmann via «Claude»".
    created_via: str | None = None
    # The lines of a composite entry (type_code ``sammensatt``); empty for an
    # ordinary one, whose single line is the fields above.
    parts: tuple[CashFlowPart, ...] = ()
    # The avdeling, prosjekt or driftsgren of an ordinary entry, by id. Empty on
    # a composite entry, whose lines carry their own in ``parts``.
    dimension_value_ids: tuple[int, ...] = ()


def describe(
    transaction: Transaction,
    *,
    reversed_by_id: int | None = None,
    created_by_name: str | None = None,
    created_via: str | None = None,
) -> CashFlowView | None:
    """Project a voucher onto the cash-flow shape, or ``None`` if it has none.

    Only vouchers with a payment-account line can be shown as a payment. Every
    entry the register creates has one; a voucher posted by some future feature
    into the same journal might not, and dropping it from this listing is
    better than misreporting its amount as a cash movement.

    ``created_by_name`` is passed in rather than read through a relationship on
    the voucher. This function is synchronous and is called on freshly flushed
    objects, so touching a lazy relationship here would raise ``MissingGreenlet``
    inside whatever request happened to be reading (the same reason
    ``reversed_by_id`` is a parameter). :func:`list_cash_flows` resolves the
    whole page's names in one query; a caller that just posted the voucher
    already knows the name, because it is the caller's own.
    """
    if transaction.voucher_type in {
        Z_REPORT_VOUCHER_TYPE,
        PAYMENT_SETTLEMENT_VOUCHER_TYPE,
        FX_REVALUATION_VOUCHER_TYPE,
        "forholdsmessig_mva",
        "fiskerioppgjor",
    }:
        return _describe_oppgjor(
            transaction,
            reversed_by_id=reversed_by_id,
            created_by_name=created_by_name,
            created_via=created_via,
        )
    # Sort deterministically by record_id: PostgreSQL returns selectinload
    # collections in arbitrary heap order without an explicit order_by.
    ordered = sorted(transaction.lines, key=_record_id_sort_key)
    payment = next(
        (line for line in ordered if line.account.account_number in PAYMENT_ACCOUNTS),
        None,
    )
    if payment is None:
        payment = next(
            (line for line in ordered if line.account.is_bank_account),
            None,
        )
    if payment is None:
        payment = next(
            (line for line in ordered if line.account.account_number == CREDIT_CARD_ACCOUNT),
            None,
        )
    if payment is None:
        # Reminder fee/interest vouchers and bad-debt write-offs settle against
        # 1500 Kundefordringer rather than a bank/cash account; allow describe()
        # to summarise them when POST /cashflow/{voucher_id}/reversal reverses one.
        if transaction.voucher_type in {
            REMINDER_VOUCHER_TYPE,
            BAD_DEBT_VOUCHER_TYPE,
            PAYMENT_REALLOCATION_VOUCHER_TYPE,
        }:
            return _describe_receivable_adjustment(
                transaction,
                reversed_by_id=reversed_by_id,
                created_by_name=created_by_name,
                created_via=created_via,
            )
        return None
    if transaction.voucher_type == COMPOSITE_TYPE:
        return _describe_composite(
            transaction,
            payment,
            reversed_by_id=reversed_by_id,
            created_by_name=created_by_name,
            created_via=created_via,
        )
    if transaction.voucher_type in {
        INVOICE_PAYMENT_VOUCHER_TYPE,
        CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    }:
        basis = next(
            (line for line in ordered if line.account.account_number == RECEIVABLES_ACCOUNT),
            None,
        )
    elif transaction.voucher_type == TAX_SETTLEMENT_VOUCHER_TYPE:
        preferred_tax_accounts = (TAX_PAYABLE_ACCOUNT, ADVANCE_TAX_ACCOUNT, PRIVATE_ACCOUNT)
        basis = next(
            (
                line
                for acc_no in preferred_tax_accounts
                for line in ordered
                if line.account.account_number == acc_no
            ),
            None,
        )
        if basis is None:
            basis = next(
                (
                    line
                    for line in ordered
                    if line.account.account_number not in PAYMENT_ACCOUNTS
                    and line.account.account_number != payment.account.account_number
                    and line.account.account_number not in VAT_ACCOUNTS
                ),
                None,
            )
    else:
        non_payment_non_vat = [
            line
            for line in ordered
            if line.account.account_number not in PAYMENT_ACCOUNTS
            and line.account.account_number != payment.account.account_number
            and line.account.account_number not in VAT_ACCOUNTS
        ]
        # Prefer lines carrying entry_type or tax_code over secondary cost lines
        # (such as the non-deductible import-VAT cost line on codes 82/84/87/89/92).
        basis = next(
            (
                line
                for line in non_payment_non_vat
                if line.entry_type is not None or line.tax_code is not None
            ),
            non_payment_non_vat[0] if non_payment_non_vat else None,
        )
        if basis is None:
            # Bank-to-cash transfers (e.g. 1920 <-> 1900) have two distinct
            # PAYMENT_ACCOUNTS lines; use the counter payment account as basis.
            basis = next(
                (
                    line
                    for line in ordered
                    if line is not payment
                    and line.account.account_number != payment.account.account_number
                    and line.account.account_number not in VAT_ACCOUNTS
                ),
                None,
            )
    # Border VAT paid on a tollpass (codes 14 and 15) has no basis account: the
    # whole payment went to 2710, and that line carries the tax information.
    # Without this fallback such a payment would vanish from the register while
    # still sitting in the books.
    tax_only = basis is None
    if basis is None:
        basis = next((line for line in ordered if line.tax_code is not None), None)
    if basis is None:
        return None

    debit = payment.debit or ZERO
    credit = payment.credit or ZERO
    gross = debit if debit > ZERO else credit
    is_settlement_voucher = transaction.voucher_type in {
        INVOICE_PAYMENT_VOUCHER_TYPE,
        SUPPLIER_PAYMENT_VOUCHER_TYPE,
        CREDIT_NOTE_REFUND_VOUCHER_TYPE,
        TAX_SETTLEMENT_VOUCHER_TYPE,
        ADVANCE_TAX_VOUCHER_TYPE,
    }
    if is_settlement_voucher:
        # Invoice settlements (including 1-to-many payments, FX agio/disagio
        # lines on 8060/8160, and customer overpayments on 2900), supplier
        # payments, and credit-note refunds carry zero VAT. Reading only the
        # first 1500/2400 line as ``net`` would misreport the remaining lines
        # as VAT via ``gross - net``.
        net = gross
        vat = ZERO
        settlement_parties = [
            line.party
            for line in ordered
            if line.account.account_number not in PAYMENT_ACCOUNTS
            and line.account.account_number != payment.account.account_number
            and line.account.account_number not in VAT_ACCOUNTS
            and line.party is not None
        ]
        distinct_party_ids = {p.id for p in settlement_parties}
        resolved_party = settlement_parties[0] if len(distinct_party_ids) == 1 else None
    else:
        net = (basis.debit or ZERO) if (basis.debit or ZERO) > ZERO else (basis.credit or ZERO)
        if tax_only:
            net = ZERO
        # Read from the line rather than derived as gross - net, because the two
        # disagree for an import: the VAT there is computed on top of what was paid
        # instead of carved out of it, so gross equals net and the subtraction says
        # zero for an amount that is really 6 777,12. The line carries the figure
        # the posting actually used, which is true for both shapes.
        stated = (basis.debit_tax_amount or ZERO) + (basis.credit_tax_amount or ZERO)
        vat = stated if stated > ZERO else gross - net
        resolved_party = basis.party

    return CashFlowView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        direction=CashFlowDirection.INN if debit > ZERO else CashFlowDirection.UT,
        type_code=transaction.voucher_type,
        gross_amount=gross,
        net_amount=net,
        vat_amount=vat,
        account_number=basis.account.account_number,
        account_description=basis.account.description,
        tax_code=basis.tax_code.code if basis.tax_code is not None else None,
        party_id=resolved_party.id if resolved_party is not None else None,
        party_name=resolved_party.name if resolved_party is not None else None,
        payment_account=payment.account.account_number,
        description=transaction.description,
        is_reversal=transaction.reverses_transaction_pk is not None,
        reversed_by_id=reversed_by_id,
        # A plain column on the voucher, so no second query: the correction
        # knows what it replaced, and the register reads it straight off.
        corrects_id=transaction.corrects_transaction_pk,
        created_by_id=transaction.created_by_user_id,
        # Never a fallback name. A voucher with an author whose name the caller
        # did not resolve, and a voucher with no author at all, are different
        # facts, and the interface says «ukjent» for the second one only.
        created_by_name=created_by_name,
        created_via=created_via,
        dimension_value_ids=dimensions.allocated_ids(basis),
    )


def _describe_oppgjor(
    transaction: Transaction,
    *,
    reversed_by_id: int | None,
    created_by_name: str | None,
    created_via: str | None,
) -> CashFlowView | None:
    """Project a Z-report (dagsoppgjor) or payment settlement voucher onto CashFlowView.

    Allows normal voucher reversal via ``POST /cashflow/{voucher_id}/reversal`` to
    return a clean summary even when the voucher settles through clearing account
    1580 or gift-card liability 2900 instead of 1900/1920.
    """
    if not transaction.lines:
        return None
    settlement_accounts = PAYMENT_ACCOUNTS | {PAYMENT_CLEARING_ACCOUNT, CUSTOMER_ADVANCE_ACCOUNT}
    ordered = sorted(transaction.lines, key=_record_id_sort_key)
    payment = next(
        (ln for ln in ordered if ln.account.account_number in settlement_accounts),
        None,
    )
    if payment is None:
        payment = next(
            (
                ln
                for ln in ordered
                if ln.account.is_bank_account
                or ln.account.account_number
                in {CREDIT_CARD_ACCOUNT, PAYABLES_ACCOUNT, RECEIVABLES_ACCOUNT}
            ),
            ordered[0],
        )
    contra_accounts = settlement_accounts | {payment.account.account_number}
    basis = next(
        (
            ln
            for ln in ordered
            if ln.account.account_number not in contra_accounts
            and ln.account.account_number not in VAT_ACCOUNTS
            and ln.account.account_number.startswith("3")
        ),
        None,
    )
    if basis is None:
        basis = next(
            (
                ln
                for ln in ordered
                if ln.account.account_number not in contra_accounts
                and ln.account.account_number not in VAT_ACCOUNTS
            ),
            ordered[-1],
        )
    gross = sum((ln.debit or ZERO for ln in ordered), start=ZERO)
    vat = sum(
        (
            (ln.debit or ZERO) + (ln.credit or ZERO)
            for ln in ordered
            if ln.account.account_number in VAT_ACCOUNTS
        ),
        start=ZERO,
    )
    net = gross - vat
    direction = CashFlowDirection.INN if (payment.debit or ZERO) > ZERO else CashFlowDirection.UT
    return CashFlowView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        direction=direction,
        type_code=transaction.voucher_type,
        gross_amount=gross,
        net_amount=net,
        vat_amount=vat,
        account_number=basis.account.account_number,
        account_description=basis.account.description,
        tax_code=basis.tax_code.code if basis.tax_code is not None else None,
        party_id=basis.party.id if basis.party is not None else None,
        party_name=basis.party.name if basis.party is not None else None,
        payment_account=payment.account.account_number,
        description=transaction.description,
        is_reversal=transaction.reverses_transaction_pk is not None,
        reversed_by_id=reversed_by_id,
        corrects_id=transaction.corrects_transaction_pk,
        created_by_id=transaction.created_by_user_id,
        created_by_name=created_by_name,
        created_via=created_via,
        dimension_value_ids=dimensions.allocated_ids(basis),
    )


def _describe_receivable_adjustment(
    transaction: Transaction,
    *,
    reversed_by_id: int | None,
    created_by_name: str | None,
    created_via: str | None,
) -> CashFlowView | None:
    """Project a reminder or bad-debt write-off voucher (settled on 1500) onto CashFlowView."""
    ordered = sorted(transaction.lines, key=_record_id_sort_key)
    receivable = next(
        (line for line in ordered if line.account.account_number == RECEIVABLES_ACCOUNT),
        None,
    )
    if receivable is None:
        return None
    basis = next(
        (
            line
            for line in ordered
            if line.account.account_number != RECEIVABLES_ACCOUNT
            and line.account.account_number not in VAT_ACCOUNTS
        ),
        None,
    )
    if basis is None:
        return None

    debit = receivable.debit or ZERO
    credit = receivable.credit or ZERO
    gross = debit if debit > ZERO else credit
    vat = sum(
        (
            (line.debit or ZERO) + (line.credit or ZERO)
            for line in transaction.lines
            if line.account.account_number in VAT_ACCOUNTS
        ),
        start=ZERO,
    )
    net = gross - vat
    return CashFlowView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        direction=CashFlowDirection.INN if debit > ZERO else CashFlowDirection.UT,
        type_code=transaction.voucher_type,
        gross_amount=gross,
        net_amount=net,
        vat_amount=vat,
        account_number=basis.account.account_number,
        account_description=basis.account.description,
        tax_code=basis.tax_code.code if basis.tax_code is not None else None,
        party_id=receivable.party.id if receivable.party is not None else None,
        party_name=receivable.party.name if receivable.party is not None else None,
        payment_account=receivable.account.account_number,
        description=transaction.description,
        is_reversal=transaction.reverses_transaction_pk is not None,
        reversed_by_id=reversed_by_id,
        corrects_id=transaction.corrects_transaction_pk,
        created_by_id=transaction.created_by_user_id,
        created_by_name=created_by_name,
        created_via=created_via,
        dimension_value_ids=dimensions.allocated_ids(basis),
    )


def _describe_composite(
    transaction: Transaction,
    payment: TransactionLine,
    *,
    reversed_by_id: int | None,
    created_by_name: str | None,
    created_via: str | None,
) -> CashFlowView | None:
    """A composite voucher: the bank movement, and the lines it is made of.

    The headline figures describe the movement as a whole. ``vat_amount`` is
    the VAT that moved *with the money*, netted: on a settlement, the output VAT
    on the milk less the input VAT on the feed set off against it. Reverse
    charge does not count, since nobody paid it. ``net_amount`` is the rest. The
    account and the category on the headline are the first line's, which is
    what the person entered first and almost always the trade the voucher is
    about.
    """
    parts = _parts(transaction)
    if not parts:
        return None
    debit = payment.debit or ZERO
    credit = payment.credit or ZERO
    incoming = debit > ZERO
    gross = debit if incoming else credit
    moved_vat = ZERO
    for part in parts:
        seed = TAX_CODES_BY_CODE.get(part.tax_code) if part.tax_code is not None else None
        if seed is not None and seed.reverse_charge:
            continue
        same_way = (part.direction is CashFlowDirection.INN) is incoming
        moved_vat += part.vat_amount if same_way else -part.vat_amount
    first = parts[0]
    ordered = sorted(transaction.lines, key=_record_id_sort_key)
    trade_lines = [line for line in ordered if line.entry_type is not None]
    party = next((line.party for line in trade_lines if line.party is not None), None)
    return CashFlowView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        direction=CashFlowDirection.INN if incoming else CashFlowDirection.UT,
        type_code=COMPOSITE_TYPE,
        gross_amount=gross,
        net_amount=gross - moved_vat,
        vat_amount=moved_vat,
        account_number=first.account_number,
        account_description=first.account_description,
        # Several codes, so none on the headline; each line carries its own.
        tax_code=None,
        party_id=party.id if party is not None else None,
        party_name=party.name if party is not None else None,
        payment_account=payment.account.account_number,
        description=transaction.description,
        is_reversal=transaction.reverses_transaction_pk is not None,
        reversed_by_id=reversed_by_id,
        corrects_id=transaction.corrects_transaction_pk,
        created_by_id=transaction.created_by_user_id,
        created_by_name=created_by_name,
        created_via=created_via,
        parts=parts,
    )


async def list_cash_flows(
    db: AsyncSession,
    *,
    company: Company,
    financial_year: int | None = None,
    direction: cashflow.CashFlowDirection | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    party_pk: int | None = None,
    search: str | None = None,
    include_reversed: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> list[CashFlowView]:
    """The register, newest first."""
    # The opening balance is not a payment, though it puts money on 1920: it is
    # what the bank held when the books arrived, and listed here it would read
    # as the year's largest receipt.
    # Nor the vouchers brought from the previous program: the register reads a
    # voucher back as one of its own categories, and those were booked by
    # another program's rules. They count in the year's figures all the same.
    # Nor manual vouchers, for the same reason: a reclassification onto 1920
    # read back as a payment would show a category nobody chose. They are listed
    # on their own page, and count in the figures too. So is the year's
    # depreciation, which moves no money at all.
    # Cash-flow entries live exclusively in the KONTANT journal (CASH_JOURNAL_ID).
    # Filtering positively in SQL before LIMIT/OFFSET guarantees that high-volume
    # non-cashflow journals (SALG, MVA, AVS, TELLING, UTTAK, MVAJ, LAGER, IB,
    # IMPORT, MANUELT, KJOP, LONN, etc.) never truncate pages or leak SALG
    # reminder/bad-debt vouchers into the cash-flow register.
    query = _voucher_query().where(
        Journal.company_id == company.id,
        Transaction.posted_at.is_not(None),
        Journal.journal_id == CASH_JOURNAL_ID,
    )
    if not include_reversed:
        rev_alias = aliased(Transaction, name="list_cash_flows_reversal")
        query = query.where(
            Transaction.reverses_transaction_pk.is_(None),
            ~select(rev_alias.id)
            .where(
                rev_alias.reverses_transaction_pk == Transaction.id,
                rev_alias.posted_at.is_not(None),
            )
            .exists(),
        )
    if financial_year is not None:
        query = query.where(Transaction.financial_year == financial_year)
    if from_date is not None:
        query = query.where(Transaction.transaction_date >= from_date)
    if to_date is not None:
        query = query.where(Transaction.transaction_date <= to_date)
    if party_pk is not None:
        if party_pk < 1 or party_pk > _MAX_PG_INT32:
            return []
        query = query.where(
            select(TransactionLine.id)
            .where(
                TransactionLine.transaction_pk == Transaction.id,
                TransactionLine.party_id == party_pk,
            )
            .exists()
        )
    if search is not None and (cleaned_search := search.replace("\x00", "").strip()):
        pattern = ilike_pattern(cleaned_search)
        query = query.where(
            or_(
                Transaction.description.ilike(pattern, escape="\\"),
                Transaction.transaction_id.ilike(pattern, escape="\\"),
                Transaction.source_document_id.ilike(pattern, escape="\\"),
            )
        )
    needs_post_filter = direction is not None
    ordered = query.order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
    if not needs_post_filter:
        ordered = ordered.limit(limit).offset(offset)
    transactions = list(await db.scalars(ordered))
    reversals = await _reversal_map(db, [t.id for t in transactions], company_id=company.id)
    authors = await _author_names(db, [t.created_by_user_id for t in transactions])
    keys = await _key_names(db, [t.created_via_agent_key_id for t in transactions])
    views = [
        view
        for t in transactions
        if (
            view := describe(
                t,
                reversed_by_id=reversals.get(t.id),
                created_by_name=(
                    None if t.created_by_user_id is None else authors.get(t.created_by_user_id)
                ),
                created_via=(
                    None
                    if t.created_via_agent_key_id is None
                    else keys.get(t.created_via_agent_key_id)
                ),
            )
        )
        is not None
    ]
    if direction is not None:
        views = [view for view in views if view.direction == direction]
    if not include_reversed:
        views = [view for view in views if view.reversed_by_id is None and not view.is_reversal]
    if needs_post_filter:
        views = views[offset : offset + limit]
    return views


async def _reversal_map(
    db: AsyncSession, voucher_pks: Sequence[int], *, company_id: int | None = None
) -> dict[int, int]:
    """``{original id: reversal id}`` for the given posted vouchers."""
    if not voucher_pks:
        return {}
    stmt = select(Transaction.reverses_transaction_pk, Transaction.id).where(
        Transaction.reverses_transaction_pk.in_(voucher_pks),
        Transaction.posted_at.is_not(None),
    )
    if company_id is not None:
        stmt = stmt.join(Journal, Journal.id == Transaction.journal_id).where(
            Journal.company_id == company_id
        )
    rows = await db.execute(stmt)
    return {original: reversal for original, reversal in rows if original is not None}


async def _author_names(db: AsyncSession, user_ids: Sequence[int | None]) -> dict[int, str]:
    """``{user id: full name}`` for the people who entered a page of vouchers.

    One query for the whole page, and by id rather than through a relationship
    on the voucher: a ``selectinload`` would work for the listing and be a
    ``MissingGreenlet`` waiting to happen everywhere else :func:`describe` is
    called on a freshly built object.

    Not filtered by company, and it does not need to be. The ids come off this
    company's own vouchers, so the only names this can return are of people who
    were entering them, including somebody since removed from the books, which
    is the answer that is true: they did make the entry. Nothing here reaches a
    user the caller could not already name, so it is not a way around the
    company wall (docs/company-isolation.md).
    """
    wanted = {user_id for user_id in user_ids if user_id is not None}
    if not wanted:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(wanted)))
    return {row.id: row.full_name for row in rows}


async def _key_names(db: AsyncSession, key_ids: Sequence[int | None]) -> dict[int, str]:
    """``{key id: name}`` for the keys a page of vouchers was registered through.

    Not filtered by company, for the reason :func:`_author_names` gives: the
    ids come off this company's own vouchers, never from a request, and a key
    belongs to one company, so every name this can return is one of these
    books' own keys.
    """
    wanted = {key_id for key_id in key_ids if key_id is not None}
    if not wanted:
        return {}
    rows = await db.execute(select(AgentKey.id, AgentKey.name).where(AgentKey.id.in_(wanted)))
    return {row.id: row.name for row in rows}
