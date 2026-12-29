"""Recording cash-flow and composite vouchers and posting reversals."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import cashflow, dimensions, kontoplan, landbruk, parties, posting
from myntos.domain.ledger.chart import (
    ACCRUAL_JOURNAL_ID,
    ADVANCE_TAX_VOUCHER_TYPE,
    BAD_DEBT_VOUCHER_TYPE,
    CLOSING_JOURNAL_ID,
    COUNT_JOURNAL_ID,
    CREDIT_CARD_ACCOUNT,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    DEPRECIATION_JOURNAL_ID,
    FX_REVALUATION_VOUCHER_TYPE,
    IMPORT_JOURNAL_ID,
    INVOICE_PAYMENT_VOUCHER_TYPE,
    LAAN_JOURNAL_ID,
    MANUAL_JOURNAL_ID,
    OPENING_JOURNAL_ID,
    PAYMENT_ACCOUNTS,
    PAYMENT_REALLOCATION_VOUCHER_TYPE,
    PAYMENT_SETTLEMENT_VOUCHER_TYPE,
    PAYROLL_JOURNAL_ID,
    PURCHASE_JOURNAL_ID,
    RECEIVABLES_ACCOUNT,
    REISE_JOURNAL_ID,
    REMINDER_VOUCHER_TYPE,
    SETTLEMENT_JOURNAL_ID,
    SUPPLIER_PAYMENT_VOUCHER_TYPE,
    TAX_JOURNAL_ID,
    TAX_SETTLEMENT_VOUCHER_TYPE,
    VERDIPAPIR_JOURNAL_ID,
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
    WITHDRAWAL_JOURNAL_ID,
    Z_REPORT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    AlreadyReversedError,
    CannotReverseHereError,
    CashFlowTypeNotAllowedError,
    ChartIncompleteError,
    InactiveAccountError,
    InvalidAccountNumberError,
    InvalidCompositeEntryError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Party,
    Transaction,
    TransactionLine,
)

from ._common import _MAX_PG_INT32, COMPOSITE_TYPE, MAX_COMPOSITE_PARTS, ZERO, PaymentMethod
from .allocation import (
    _accounts_for,
    _allocate,
    _cash_journal,
    _check_gross,
    _next_voucher_number,
    _numbered,
    _trade,
    get_voucher,
)
from .financial_years import ensure_financial_year


def _resolve_payment_account(
    accounts: dict[str, Account],
    *,
    payment_method: PaymentMethod,
    payment_account_number: str | None,
) -> Account:
    """Resolve and validate the payment/settlement GL account for a cash-flow voucher.

    Missing default system accounts (1920/1900/2385) remain ``ChartIncompleteError``
    (500), whereas an explicit caller-supplied ``payment_account_number`` that does
    not exist in the chart returns ``AccountNotFoundError`` (404).
    """
    cleaned_override = (
        payment_account_number.replace("\x00", "").strip() if payment_account_number else ""
    )
    has_custom_override = bool(
        cleaned_override and cleaned_override != payment_method.account_number
    )
    if has_custom_override and payment_method is not PaymentMethod.BANK:
        raise InvalidAccountNumberError(
            "egen bank- eller meglerkonto kan bare oppgis når betalingsmåte er bank"
        )
    resolved_number = cleaned_override if has_custom_override else payment_method.account_number
    payment_account = accounts.get(resolved_number)
    if payment_account is None:
        if has_custom_override:
            raise AccountNotFoundError(f"kontoplanen har ingen konto {resolved_number}")
        raise ChartIncompleteError(f"kontoplanen mangler konto {resolved_number}")
    if not payment_account.is_active:
        raise InactiveAccountError(
            f"konto {payment_account.account_number} er deaktivert. Aktiver den i kontoplanen, "
            "eller velg en annen betalingsmåte"
        )
    if has_custom_override and (
        payment_account.account_number == CREDIT_CARD_ACCOUNT
        or not kontoplan.counts_as_bank(payment_account)
    ):
        raise InvalidAccountNumberError(
            f"konto {payment_account.account_number} er ikke en bank- eller meglerkonto "
            "(bruk 1920, 1900 eller en konto merket som bankkonto i kontoplanen, f.eks. 1960)"
        )
    return payment_account


async def record_cash_flow(
    db: AsyncSession,
    *,
    company: Company,
    type_code: str,
    occurred_on: date,
    gross_amount: Decimal,
    description: str,
    tax_code: str | None = None,
    vat_amount: Decimal | None = None,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    payment_account_number: str | None = None,
    party_pk: int | None = None,
    corrects_pk: int | None = None,
    created_by_user_id: int | None = None,
    account_number: str | None = None,
    dimension_value_ids: Sequence[int] = (),
) -> Transaction:
    """Record one payment in or out as a posted voucher.

    ``gross_amount`` is what actually moved, VAT included, because that is
    the number on the bank statement and the only one the user can read off
    without doing arithmetic. The split into net and VAT is derived, and
    derived in the one way that keeps the voucher balanced
    (:func:`~myntos.domain.ledger.posting.split_gross`).

    ``party_pk`` names the customer or supplier, and is optional: plenty of
    payments have no counterparty worth registering, and demanding one would
    make people invent placeholder suppliers, which is worse than the field
    being empty.

    The entry is posted immediately rather than left as a draft. The money has
    moved; there is nothing provisional about it. That makes it immutable, so
    :func:`reverse_cash_flow` is how a mistake is undone.

    ``corrects_pk`` names the entry this one was written to replace, and is set
    only by the correction flow: reverse the original, post this in its place,
    and record which is which. Without it the replacement is indistinguishable
    from an unrelated payment made the same day, and the three vouchers a
    correction leaves behind cannot be read back as one event.

    ``created_by_user_id`` is the person doing the entering, and every caller
    with a session should pass it: on books with two people on them it is the
    only thing that says which of them booked this. It defaults to ``None``
    rather than being required because the column is honestly nullable (see
    :class:`~myntos.domain.ledger.models.Transaction`), and a required argument
    would tempt a caller without a user into passing a placeholder id, which is
    worse than an empty field.

    ``account_number`` books the amount to another account of the same type
    than the category's own, one the company added to its kontoplan; see
    :func:`_basis_account` for what may be chosen.

    ``dimension_value_ids`` are the avdeling, prosjekt or driftsgren the trade
    belongs to, at most one per dimension, resolved through the company
    (:func:`myntos.domain.ledger.dimensions.resolve`) and put on the trade's own
    lines (:func:`_allocate`).
    """
    entry_type = cashflow.get_type(type_code)
    if (
        entry_type.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
        and not cashflow.allows_private_withdrawal(company.organisation_form)
    ):
        raise CashFlowTypeNotAllowedError(
            cashflow.private_withdrawal_refusal_message(company.organisation_form)
        )
    landbruk.require_segment(company, entry_type.segment)
    gross = _check_gross(gross_amount)
    cleaned_account_number = (account_number or "").strip() or None
    cleaned_description = description.replace("\x00", "").strip()[:255]
    # Seed any missing on-demand accounts BEFORE locking ``occurred_on.year``:
    # ``kontoplan.create_account`` locks open ``FinancialYear`` rows FOR SHARE
    # in ascending order, so calling it after locking a later year would invert
    # the lock order and risk an AB-BA deadlock against multi-year FOR UPDATE
    # locks (e.g. ``change_first_financial_year``). If ``ensure_financial_year``
    # refuses the date, the enclosing transaction rolls back cleanly.
    accounts = await _accounts_for(
        db,
        company,
        [(entry_type, cleaned_account_number)],
        payment_method=payment_method,
    )
    financial_year = await ensure_financial_year(db, company, occurred_on.year, on=occurred_on)
    journal = await _cash_journal(db, company)
    payment_account = _resolve_payment_account(
        accounts,
        payment_method=payment_method,
        payment_account_number=payment_account_number,
    )
    effective_basis_no = cleaned_account_number or entry_type.account_number
    if payment_method is PaymentMethod.KREDITTKORT and effective_basis_no == CREDIT_CARD_ACCOUNT:
        raise InvalidAccountNumberError(
            "betaling av kredittkort må føres via bankkonto eller kontant, ikke kredittkort"
        )
    if payment_method is PaymentMethod.KREDITTKORT and effective_basis_no == RECEIVABLES_ACCOUNT:
        raise InvalidAccountNumberError(
            "innbetaling på kundefordring må føres via bankkonto eller kontant, ikke kredittkort"
        )
    if effective_basis_no == payment_account.account_number:
        raise InvalidAccountNumberError(
            f"konto {payment_account.account_number} kan ikke brukes både som motkonto og "
            "betalingskonto"
        )
    # Resolved through the company, so a party id belonging to another tenant
    # is not found rather than quietly attached.
    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )
    chosen = await dimensions.resolve(db, company=company, value_ids=dimension_value_ids)
    if party is None and cashflow.is_subledger_settlement(entry_type):
        # Serialize unallocated 1500/2400 balance checks on the cash journal
        # (preserving FinancialYear FOR SHARE -> Journal FOR UPDATE order) so
        # concurrent party-less settlements cannot overspend unallocated balance.
        await db.execute(select(Journal.id).where(Journal.id == journal.id).with_for_update())
    trade = await _trade(
        db,
        company=company,
        entry_type=entry_type,
        occurred_on=occurred_on,
        gross=gross,
        description=cleaned_description,
        tax_code=tax_code,
        account_number=cleaned_account_number,
        party=party,
        accounts=accounts,
        vat_amount=vat_amount,
    )
    _allocate(trade, chosen)
    is_incoming = trade.cash > ZERO
    payment_line = TransactionLine(
        account=payment_account,
        description=cleaned_description,
        debit=gross if is_incoming else ZERO,
        credit=ZERO if is_incoming else gross,
    )

    if corrects_pk is not None:
        if corrects_pk < 1 or corrects_pk > _MAX_PG_INT32:
            raise VoucherNotFoundError("finner ikke bilaget som rettes")
        owned_original = await db.scalar(
            select(Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Transaction.id == corrects_pk, Journal.company_id == company.id)
        )
        if owned_original is None:
            raise VoucherNotFoundError("finner ikke bilaget som rettes")
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await _next_voucher_number(db, journal.id, financial_year.year),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=cleaned_description,
        # SAF-T TransactionType. Storing the catalogue code here is what lets a
        # voucher be read back as the category the user chose, without a
        # parallel table that could disagree with the postings. A partial-VAT
        # override produces two basis lines (taxable + VAT-free remainder), so
        # it is stored as COMPOSITE_TYPE and reads back line by line.
        voucher_type=COMPOSITE_TYPE if trade.split_vat else entry_type.code,
        corrects_transaction_pk=corrects_pk,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = _numbered([payment_line, *trade.lines])
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


@dataclass(frozen=True)
class CompositePart:
    """One line of a composite entry: a category and the gross amount it moved.

    The same fields as an ordinary entry, minus the ones the voucher owns (the
    date, the payment method, the counterparty). ``description`` defaults to the
    voucher's own text.
    """

    type_code: str
    gross_amount: Decimal
    tax_code: str | None = None
    account_number: str | None = None
    description: str | None = None
    #: The avdeling, prosjekt or driftsgren this line belongs to: a settlement's
    #: milk to the milk production, the feed set off against it perhaps to the
    #: sheep.
    dimension_value_ids: tuple[int, ...] = ()
    #: Optional per-line party override; defaults to the voucher's ``party_pk``.
    party_pk: int | None = None


async def record_composite(
    db: AsyncSession,
    *,
    company: Company,
    occurred_on: date,
    description: str,
    parts: Sequence[CompositePart],
    payment_method: PaymentMethod = PaymentMethod.BANK,
    payment_account_number: str | None = None,
    party_pk: int | None = None,
    corrects_pk: int | None = None,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Record one bank movement that several trades netted into, as one voucher.

    The register's rule is one payment, one category. Plenty of real payments
    are several: the dairy pays for the month's milk less the levy, the share
    it keeps and the feed it sold the farmer; Vipps pays out the day's sales
    less its fee; a receipt from a shop has food at 15 % and a light bulb at
    25 %; a loan instalment is interest and repayment. Booked as one category,
    each of those is wrong somewhere: the net milk money on 3071 understates
    the sale and the VAT on it, the fee vanishes into the sales figure.

    So each trade is a line of its own, with its own category, amount, VAT code
    and account, built by exactly the same rules as an ordinary entry
    (:func:`_trade`), and one payment line carries what they net to. Lines going
    the other way from the bank movement are fine and expected: a settlement is
    money in with deductions out. Lines that cancel to nothing are refused,
    because then no money moved and there is nothing for the bank line to say.

    The voucher is filed as ``sammensatt`` and reads back line by line
    (:class:`CashFlowPart`). It is posted at once and immutable like any other
    entry, reversed or corrected as a whole.
    """
    if len(parts) < 2:
        raise InvalidCompositeEntryError(
            "et sammensatt bilag må ha minst to linjer. Én linje føres som en vanlig betaling"
        )
    if len(parts) > MAX_COMPOSITE_PARTS:
        raise InvalidCompositeEntryError(
            f"et sammensatt bilag kan ha høyst {MAX_COMPOSITE_PARTS} linjer"
        )
    types = [cashflow.get_type(part.type_code) for part in parts]
    for entry_type in types:
        if (
            entry_type.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
            and not cashflow.allows_private_withdrawal(company.organisation_form)
        ):
            raise CashFlowTypeNotAllowedError(
                cashflow.private_withdrawal_refusal_message(company.organisation_form)
            )
        landbruk.require_segment(company, entry_type.segment)
    grosses = [_check_gross(part.gross_amount) for part in parts]
    cleaned_accounts = [(part.account_number or "").strip() or None for part in parts]
    cleaned_description = description.replace("\x00", "").strip()[:255]
    # Seed any missing on-demand accounts before locking ``occurred_on.year``
    # (see ``record_cash_flow`` for the canonical ascending FY lock order).
    accounts = await _accounts_for(
        db,
        company,
        list(zip(types, cleaned_accounts, strict=True)),
        payment_method=payment_method,
    )
    financial_year = await ensure_financial_year(db, company, occurred_on.year, on=occurred_on)
    journal = await _cash_journal(db, company)
    payment_account = _resolve_payment_account(
        accounts,
        payment_method=payment_method,
        payment_account_number=payment_account_number,
    )
    if payment_method is PaymentMethod.KREDITTKORT and any(
        (cleaned_acct or entry_type.account_number) == CREDIT_CARD_ACCOUNT
        for entry_type, cleaned_acct in zip(types, cleaned_accounts, strict=True)
    ):
        raise InvalidAccountNumberError(
            "betaling av kredittkort må føres via bankkonto eller kontant, ikke kredittkort"
        )
    if payment_method is PaymentMethod.KREDITTKORT and any(
        (cleaned_acct or entry_type.account_number) == RECEIVABLES_ACCOUNT
        for entry_type, cleaned_acct in zip(types, cleaned_accounts, strict=True)
    ):
        raise InvalidAccountNumberError(
            "innbetaling på kundefordring må føres via bankkonto eller kontant, ikke kredittkort"
        )
    if any(
        (cleaned_acct or entry_type.account_number) == payment_account.account_number
        for entry_type, cleaned_acct in zip(types, cleaned_accounts, strict=True)
    ):
        raise InvalidAccountNumberError(
            f"konto {payment_account.account_number} kan ikke brukes både som motkonto og "
            "betalingskonto"
        )
    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )
    part_parties: list[Party | None] = []
    for part in parts:
        if part.party_pk is not None:
            part_parties.append(
                await parties.get_party(db, company=company, party_pk=part.party_pk)
            )
        else:
            part_parties.append(party)
    chosen = [
        await dimensions.resolve(db, company=company, value_ids=part.dimension_value_ids)
        for part in parts
    ]
    if any(
        part_party is None and cashflow.is_subledger_settlement(entry_type)
        for entry_type, part_party in zip(types, part_parties, strict=True)
    ):
        # Serialize unallocated 1500/2400 balance checks on the cash journal
        # (preserving FinancialYear FOR SHARE -> Journal FOR UPDATE order).
        await db.execute(select(Journal.id).where(Journal.id == journal.id).with_for_update())
    unallocated_consumed: dict[str, Decimal] = {}
    trades = [
        await _trade(
            db,
            company=company,
            entry_type=entry_type,
            occurred_on=occurred_on,
            gross=gross,
            description=(
                (part.description or "").replace("\x00", "").strip() or cleaned_description
            )[:255],
            tax_code=part.tax_code,
            account_number=cleaned_acct,
            party=part_party,
            accounts=accounts,
            unallocated_consumed=unallocated_consumed,
        )
        for entry_type, part, gross, part_party, cleaned_acct in zip(
            types, parts, grosses, part_parties, cleaned_accounts, strict=True
        )
    ]
    for trade, values in zip(trades, chosen, strict=True):
        _allocate(trade, values)
    net = sum((trade.cash for trade in trades), ZERO)
    if net == ZERO:
        raise InvalidCompositeEntryError(
            "linjene går i null, så ingen penger har flyttet seg, og bilaget har ingen "
            "betaling å vise. Sjekk beløpene mot det som kom inn eller gikk ut på kontoen"
        )
    payment_line = TransactionLine(
        account=payment_account,
        description=cleaned_description,
        debit=max(ZERO, net),
        credit=-net if net < ZERO else ZERO,
    )
    if corrects_pk is not None:
        if corrects_pk < 1 or corrects_pk > _MAX_PG_INT32:
            raise VoucherNotFoundError("finner ikke bilaget som rettes")
        owned_original = await db.scalar(
            select(Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Transaction.id == corrects_pk, Journal.company_id == company.id)
        )
        if owned_original is None:
            raise VoucherNotFoundError("finner ikke bilaget som rettes")
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await _next_voucher_number(db, journal.id, financial_year.year),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=cleaned_description,
        voucher_type=COMPOSITE_TYPE,
        corrects_transaction_pk=corrects_pk,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = _numbered(
        [payment_line, *(line for trade in trades for line in trade.lines)]
    )
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


def _has_payment_line(transaction: Transaction) -> bool:
    """Whether ``transaction`` carries a bank, cash, or credit-card line."""
    return any(
        line.account.account_number in PAYMENT_ACCOUNTS
        or line.account.is_bank_account
        or line.account.account_number == CREDIT_CARD_ACCOUNT
        for line in transaction.lines
    )


async def reverse_cash_flow(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pk: int,
    created_by_user_id: int | None = None,
    replacing: bool = False,
    allow_mvaj: bool = False,
    allow_customs: bool = False,
    reversal_date_override: date | None = None,
    fx_reversal_mode: Literal["nytt_aar", "rett"] = "nytt_aar",
    description_override: str | None = None,
) -> Transaction:
    """Reverse a posted entry.

    The reversal lands in the **original's** period, so the year's figures net
    to zero rather than leaving a hole in one month and a bump in another. If
    that year is already closed the correction cannot go there, and the caller
    is told so instead of having it silently moved.

    ``created_by_user_id`` is whoever is undoing the entry, not whoever made it.
    The reversal is a voucher of its own and the two are frequently different
    people (the entry a colleague got wrong is exactly the one somebody else
    reverses), so copying the original's author would name the wrong person for
    the one action a reader most wants attributed.

    ``replacing`` is set by the register's corrections, which post one of its
    categories in the original's place straight after. A payment of an invoice
    is reversed from there like anything else, but not replaced: none of the
    categories pays an invoice, so the correction would leave the invoice
    unpaid and its money booked as something else.
    """
    original = await get_voucher(db, company=company, voucher_pk=voucher_pk)
    if not original.is_posted:
        raise VoucherNotFoundError("finner ikke bilaget")
    journal_code = await db.scalar(
        select(Journal.journal_id).where(Journal.id == original.journal_id)
    )
    if replacing and original.voucher_type == INVOICE_PAYMENT_VOUCHER_TYPE:
        raise CannotReverseHereError(
            "en innbetaling på en faktura rettes ikke i registeret: reverser den, og "
            "registrer den riktige innbetalingen på fakturaen"
        )
    if replacing and original.voucher_type == CREDIT_NOTE_REFUND_VOUCHER_TYPE:
        raise CannotReverseHereError(
            "en utbetaling av en kreditnota rettes ikke i registeret: reverser den, og "
            "registrer den riktige utbetalingen på kreditnotaen"
        )
    if replacing and original.voucher_type == SUPPLIER_PAYMENT_VOUCHER_TYPE:
        raise CannotReverseHereError(
            "en betaling av en leverandørfaktura rettes ikke i registeret: reverser den, og "
            "registrer den riktige betalingen på leverandørfakturaen"
        )
    if replacing and original.voucher_type in {
        REMINDER_VOUCHER_TYPE,
        BAD_DEBT_VOUCHER_TYPE,
        PAYMENT_REALLOCATION_VOUCHER_TYPE,
    }:
        raise CannotReverseHereError(
            "purregebyr, forsinkelsesrente, tapsføring og omføring av innbetaling rettes "
            "ikke i betalingsregisteret: reverser bilaget i stedet"
        )
    if replacing and original.voucher_type in {
        Z_REPORT_VOUCHER_TYPE,
        PAYMENT_SETTLEMENT_VOUCHER_TYPE,
        FX_REVALUATION_VOUCHER_TYPE,
    }:
        raise CannotReverseHereError(
            "dagsoppgjør, betalingsoppgjør og valutavurdering rettes ikke i betalingsregisteret: "
            "reverser bilaget i stedet"
        )
    if replacing and original.voucher_type in {
        VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
        "firmakort_oppgjor",
    }:
        raise CannotReverseHereError(
            "kontooverføring og firmakortoppgjør rettes ikke i betalingsregisteret: "
            "reverser bilaget i stedet"
        )
    if original.voucher_type == TAX_SETTLEMENT_VOUCHER_TYPE:
        if not _has_payment_line(original):
            raise CannotReverseHereError(
                "skatteoppgjør uten bankoppgjør kan ikke reverseres i betalingsregisteret"
            )
        if replacing:
            raise CannotReverseHereError(
                "skatteoppgjør rettes ikke i betalingsregisteret: reverser bilaget i stedet"
            )
    if original.voucher_type == ADVANCE_TAX_VOUCHER_TYPE and journal_code == TAX_JOURNAL_ID:
        if not _has_payment_line(original):
            raise CannotReverseHereError(
                "forskuddsskatt uten bankoppgjør kan ikke reverseres i betalingsregisteret"
            )
        if replacing:
            raise CannotReverseHereError(
                "forskuddsskatt ført under Avstemming rettes ikke i betalingsregisteret: "
                "reverser bilaget i stedet"
            )
    # The opening balance and the year-end closing have corrections of their
    # own (myntos.domain.arsoppgjor): replacing an opening balance reverses and
    # reposts in one step, and a closing is undone only by reopening the year,
    # which is logged with a reason. Reversed from here they would be undone
    # without either.
    if journal_code in {OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID}:
        raise CannotReverseHereError(
            "inngående balanse og årsavslutning rettes fra sine egne sider, ikke fra registeret"
        )
    # A voucher brought from the previous program is that program's entry,
    # documented in its archive. Corrected there, it comes across as the old
    # program's own reversal; reversed here, the two sets of books would part.
    if journal_code == IMPORT_JOURNAL_ID:
        raise CannotReverseHereError(
            "bilag hentet fra det gamle regnskapsprogrammet rettes der, ikke fra registeret"
        )
    # The farm's count and its private uttak are the postings of a stored list
    # (myntos.domain.arsoppgjor.buskap, .uttak). Reversed from here, the voucher
    # would be gone while its list still claimed to stand.
    if journal_code in {COUNT_JOURNAL_ID, WITHDRAWAL_JOURNAL_ID}:
        raise CannotReverseHereError(
            "telling av buskap og private uttak rettes fra sine egne sider, ikke fra registeret"
        )
    # A manual voucher is documented by a written reason, and so is undoing one
    # (bokføringsforskriften § 5-12). Its own page asks for that reason; this
    # route has nowhere to put it (myntos.domain.manuelt_bilag).
    if journal_code == MANUAL_JOURNAL_ID:
        raise CannotReverseHereError(
            "manuelle bilag reverseres og rettes under Manuelt bilag, med en begrunnelse"
        )
    # The year's depreciation is recorded per saldo beside its voucher
    # (myntos.domain.anlegg.avskrivning), and next year's saldo is built on it.
    # Reversed from here, the voucher would be gone while a later year's still
    # rested on it; its own page refuses that and reverses the later one first.
    if journal_code == DEPRECIATION_JOURNAL_ID:
        raise CannotReverseHereError(
            "avskrivningene rettes og reverseres under Anlegg, ikke fra registeret"
        )
    if journal_code == PURCHASE_JOURNAL_ID:
        raise CannotReverseHereError(
            "leverandørfakturaer reverseres under Leverandørfakturaer, ikke fra registeret"
        )
    if journal_code == ACCRUAL_JOURNAL_ID:
        raise CannotReverseHereError(
            "periodiseringsbilag reverseres under Periodisering, med en begrunnelse"
        )
    if journal_code == REISE_JOURNAL_ID:
        raise CannotReverseHereError(
            "reiseregninger, utlegg og kjørebok reverseres under Reise og kjørebok, "
            "med en begrunnelse"
        )
    if journal_code == PAYROLL_JOURNAL_ID:
        raise CannotReverseHereError("lønnskjøringer reverseres under Lønn, med en begrunnelse")
    if journal_code == LAAN_JOURNAL_ID:
        raise CannotReverseHereError(
            "lån og utbytte reverseres under Lån og utbytte, med en begrunnelse"
        )
    if journal_code == VERDIPAPIR_JOURNAL_ID:
        raise CannotReverseHereError(
            "verdipapir- og meglerkontobilag reverseres under Verdipapirer og formue, "
            "med en begrunnelse"
        )
    if journal_code == "SALG" and original.voucher_type not in {
        REMINDER_VOUCHER_TYPE,
        BAD_DEBT_VOUCHER_TYPE,
    }:
        raise CannotReverseHereError(
            "utstedte salgsfakturaer reverseres med kreditnota under Faktura, ikke i registeret"
        )
    if journal_code == SETTLEMENT_JOURNAL_ID:
        raise CannotReverseHereError("mva-oppgjørsbilag kan ikke reverseres i betalingsregisteret")
    if journal_code == "MVAJ" and not allow_mvaj:
        raise CannotReverseHereError(
            "mva-justeringsbilag reverseres under MVA-justeringer, ikke i betalingsregisteret"
        )
    if original.voucher_type == "tolldeklarasjon" and not allow_customs:
        raise CannotReverseHereError(
            "tolldeklarasjonsbilag reverseres under Toll, spesial-mva og fiskeri, "
            "ikke i betalingsregisteret"
        )
    if journal_code == TAX_JOURNAL_ID:
        if replacing:
            raise CannotReverseHereError(
                "dette bilaget rettes ikke i betalingsregisteret: reverser bilaget i stedet"
            )
        if original.voucher_type not in {
            Z_REPORT_VOUCHER_TYPE,
            PAYMENT_SETTLEMENT_VOUCHER_TYPE,
            FX_REVALUATION_VOUCHER_TYPE,
            "tolldeklarasjon",
            "forholdsmessig_mva",
            "fiskerioppgjor",
        } and not _has_payment_line(original):
            raise CannotReverseHereError("bilaget kan ikke reverseres i betalingsregisteret")
    if journal_code == "KORT":
        from myntos.domain.firmakort.models import CardTransaction

        linked_card_tx = await db.scalar(
            select(CardTransaction.id).where(
                CardTransaction.company_id == company.id,
                CardTransaction.matched_transaction_pk == original.id,
            )
        )
        if linked_card_tx is not None:
            raise CannotReverseHereError(
                "firmakortbilag reverseres under Firmakort, med en begrunnelse"
            )
    if journal_code == "LAGER":
        raise CannotReverseHereError(
            "varetellings- og lagerbilag reverseres under Lager, med en begrunnelse"
        )
    if original.reverses_transaction_pk is not None:
        raise AlreadyReversedError("et reverseringsbilag kan ikke reverseres på nytt")
    already = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already is not None:
        raise AlreadyReversedError("bilaget er allerede reversert")

    use_rev_date_as_tx_date = reversal_date_override is not None
    if reversal_date_override is not None:
        if reversal_date_override < original.gl_posting_date:
            raise CannotReverseHereError(
                f"reverseringsdato ({reversal_date_override:%d.%m.%Y}) kan ikke være før "
                f"bilagsdatoen ({original.gl_posting_date:%d.%m.%Y})"
            )
        rev_date = reversal_date_override
    elif original.voucher_type == FX_REVALUATION_VOUCHER_TYPE:
        rev_date = (
            original.gl_posting_date
            if fx_reversal_mode == "rett"
            else date(original.gl_posting_date.year + 1, 1, 1)
        )
        use_rev_date_as_tx_date = rev_date != original.gl_posting_date
    else:
        rev_date = original.gl_posting_date
    rev_tx_date = rev_date if use_rev_date_as_tx_date else original.transaction_date
    # Guard both gl_posting_date and transaction_date in canonical ascending
    # year order before locking the Journal so a reversal can never land a
    # transaction_date inside a closed financial year or locked month.
    years_by_num: dict[int, FinancialYear] = {}
    for guard_day in sorted({rev_date, rev_tx_date}, key=lambda d: (d.year, d)):
        years_by_num[guard_day.year] = await ensure_financial_year(
            db, company, guard_day.year, on=guard_day
        )
    financial_year = years_by_num[rev_date.year]
    # Lock the target journal (matching FinancialYear -> Journal order) and
    # re-verify the reversal check so concurrent double-reversals return 409
    # AlreadyReversedError instead of tripping a 500 IntegrityError.
    await db.execute(select(Journal.id).where(Journal.id == original.journal_id).with_for_update())
    already_locked = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already_locked is not None:
        raise AlreadyReversedError("bilaget er allerede reversert")
    reversal = posting.build_reversal(
        original,
        transaction_id=await _next_voucher_number(db, original.journal_id, financial_year.year),
        gl_posting_date=rev_date,
        period=rev_date.month,
        financial_year=financial_year.year,
        description=(
            description_override.replace("\x00", "").strip() or None
            if description_override is not None
            else None
        ),
    )
    if use_rev_date_as_tx_date:
        reversal.transaction_date = rev_date
    reversal.reverses_transaction_pk = original.id
    # Set here rather than in posting.build_reversal, for the same reason the
    # link above is: build_reversal mirrors the voucher's *contents*, and who
    # pressed the button is not one of them.
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()
    return reversal
