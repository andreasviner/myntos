"""Supplier invoices and accounts payable (leverandørreskontro).

Unpaid supplier invoices (leverandørfakturaer) and supplier credit notes
(leverandørkreditnotaer) are booked onto account 2400 (Leverandørgjeld) in
journal ``KJOP`` on the invoice date. Cost and input VAT (2710) land in the
invoice's period immediately, while the bank account (1920/1900) stays
untouched until money actually leaves.

**Payment state is never stored.** Paid amount, remaining balance, overdue
status and payment state are always derived from posted 2400 lines carrying
``TransactionLine.settles_supplier_invoice_pk`` and from whether the purchase
voucher (``transaction_pk``) has been reversed. Reversing a payment voucher in
the cash-flow register copies ``settles_supplier_invoice_pk`` onto the reversal
line, automatically reopening the supplier invoice without coupling the
register to accounts payable.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.errors import (
    PaymentExceedsOutstandingError,
    PaymentInFutureError,
)
from myntos.domain.ledger import (
    bankkonto,
    cashflow,
    dimensions,
    landbruk,
    parties,
    posting,
    vatstatus,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    SUPPLIER_CREDIT_NOTE_VOUCHER_TYPE,
    SUPPLIER_INVOICE_VOUCHER_TYPE,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import ChartIncompleteError, TaxCodeNotAllowedError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor.errors import (
    InvalidSupplierInvoiceError,
    NotASupplierError,
    SupplierInvoiceAlreadyReversedError,
    SupplierInvoiceHasPaymentsError,
    SupplierInvoiceNotFoundError,
    SupplierInvoiceNotPayableError,
)
from myntos.domain.leverandor.models import SupplierInvoice

_OSLO = ZoneInfo("Europe/Oslo")
_DESCRIPTION_LENGTH = 255
MAX_SUPPLIER_INVOICE_LINES = 40


class SupplierPaymentState(enum.StrEnum):
    """Derived status of a supplier invoice, read off 2400 and reversals."""

    UBETALT = "ubetalt"
    DELVIS_BETALT = "delvis_betalt"
    BETALT = "betalt"
    FORFALT = "forfalt"
    REVERSERT = "reversert"


@dataclass(frozen=True)
class SupplierInvoiceLineInput:
    """One cost line on a supplier invoice or supplier credit note."""

    type_code: str
    gross_amount: Decimal
    tax_code: str | None = None
    account_number: str | None = None
    description: str | None = None
    dimension_value_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class SupplierInvoiceLineView:
    """One posted cost line read back from the purchase voucher."""

    type_code: str | None
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    description: str
    dimension_value_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class SupplierPayment:
    """One standing payment (or credit-note refund) against a supplier invoice."""

    voucher_id: int
    voucher_no: str
    paid_on: date
    amount: Decimal
    payment_account: str


@dataclass(frozen=True)
class SupplierSettlement:
    """Derived payment state of a supplier invoice."""

    paid_amount: Decimal
    outstanding: Decimal
    payment_state: SupplierPaymentState
    overdue: bool
    reversed_by_voucher_id: int | None
    payments: tuple[SupplierPayment, ...]


@dataclass(frozen=True)
class PayablesSummary:
    """Headline figures for open supplier payables."""

    unpaid_total: Decimal
    unpaid_count: int
    overdue_total: Decimal
    overdue_count: int


def today_in_norway() -> date:
    return datetime.now(_OSLO).date()


def _kroner(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):,.2f}".replace(",", " ").replace(".", ",")


def _clean_payment_reference(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _check_purchase_type(entry_type: cashflow.CashFlowType, *, is_credit_note: bool) -> None:
    """Ensure the chosen category belongs to the purchase side of the books."""
    if is_credit_note:
        if entry_type.books_as is not CashFlowDirection.UT:
            raise InvalidSupplierInvoiceError(
                f"kategorien «{entry_type.label}» er en salgskategori og kan ikke brukes på en "
                "leverandørkreditnota"
            )
        return
    if (
        entry_type.direction is not CashFlowDirection.UT
        or entry_type.books_as is not CashFlowDirection.UT
    ):
        raise InvalidSupplierInvoiceError(
            f"kategorien «{entry_type.label}» kan ikke brukes på en leverandørfaktura. "
            "Velg en kostnads- eller kjøpskategori"
        )


async def _purchase_line(
    db: AsyncSession,
    *,
    company: Company,
    entry_type: cashflow.CashFlowType,
    invoice_date: date,
    gross: Decimal,
    description: str,
    tax_code: str | None,
    account_number: str | None,
    party: Party,
    accounts: dict[str, Account],
    is_credit_note: bool,
) -> list[TransactionLine]:
    """Build basis + VAT ledger lines for one supplier invoice or credit note line."""
    registered = vatstatus.registered_on(company, invoice_date)
    if not registered and entry_type.code in vatstatus.REGISTERED_ONLY_TYPES:
        raise TaxCodeNotAllowedError(
            f"selskapet var ikke mva-registrert {invoice_date.isoformat()}, og da er mva betalt "
            "ved innførsel en del av det varene kostet. Før hele regningen som varekjøp"
        )
    code = (
        tax_code
        if tax_code is not None
        else vatstatus.default_tax_code(entry_type.default_tax_code, registered)
    )
    allowed = vatstatus.allowed_tax_codes(registered)
    if allowed is not None and code not in allowed:
        raise TaxCodeNotAllowedError(
            f"selskapet var ikke mva-registrert {invoice_date.isoformat()}, så mva-kode {code} "
            "kan ikke brukes: den gir fradrag eller krever inn mva. Bruk kode 0, så føres hele "
            "beløpet"
        )
    basis_account = ledger_service._basis_account(
        accounts, entry_type.account_number, account_number
    )
    tax = await ledger_service._resolve_tax_code(db, company, code)
    rate = posting.rate_on(tax, invoice_date)
    seed = TAX_CODES_BY_CODE.get(code)
    reverse_charge = seed is not None and seed.reverse_charge
    vat_only = seed is not None and seed.vat_only

    if vat_only:
        net = gross
        vat = gross
    elif reverse_charge:
        net = gross
        vat = (gross * rate).quantize(Decimal("0.01"))
    else:
        net, vat = posting.split_gross(gross, rate)
        if net == ZERO:
            net, vat = gross, ZERO

    basis_line = TransactionLine(
        account=accounts[INPUT_VAT_ACCOUNT] if vat_only else basis_account,
        party=party,
        description=description,
        debit=ZERO if is_credit_note else net,
        credit=net if is_credit_note else ZERO,
        entry_type=entry_type.code,
    )
    basis = posting.quantize_money(gross / rate) if vat_only and rate > ZERO else net
    posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=basis, amount=vat)
    lines = [basis_line]

    if vat_only:
        pass
    elif vat > ZERO and reverse_charge:
        lines.append(
            TransactionLine(
                account=accounts[OUTPUT_VAT_ACCOUNT],
                description=f"Beregnet mva ved innførsel, kode {code}",
                debit=vat if is_credit_note else ZERO,
                credit=ZERO if is_credit_note else vat,
            )
        )
        if seed is not None and seed.deductible:
            lines.append(
                TransactionLine(
                    account=accounts[INPUT_VAT_ACCOUNT],
                    description=f"Fradrag innførselsmva, kode {code}",
                    debit=ZERO if is_credit_note else vat,
                    credit=vat if is_credit_note else ZERO,
                )
            )
        else:
            lines.append(
                TransactionLine(
                    account=basis_account,
                    description=f"Ikke fradragsberettiget innførselsmva, kode {code}",
                    debit=ZERO if is_credit_note else vat,
                    credit=vat if is_credit_note else ZERO,
                )
            )
    elif vat > ZERO:
        lines.append(
            TransactionLine(
                account=accounts[INPUT_VAT_ACCOUNT],
                description=f"Mva {code}",
                debit=ZERO if is_credit_note else vat,
                credit=vat if is_credit_note else ZERO,
            )
        )
    return lines


def _supplier_invoice_query() -> Select[tuple[SupplierInvoice]]:
    return select(SupplierInvoice).options(
        selectinload(SupplierInvoice.party),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.account),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.party),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.tax_code),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.analysis),
    )


async def get_supplier_invoice(
    db: AsyncSession, *, company: Company, supplier_invoice_id: int
) -> SupplierInvoice:
    """Load one supplier invoice belonging to ``company``, or raise 404."""
    invoice = await db.scalar(
        _supplier_invoice_query().where(
            SupplierInvoice.id == supplier_invoice_id,
            SupplierInvoice.company_id == company.id,
        )
    )
    if invoice is None:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")
    return invoice


async def register_supplier_invoice(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int,
    invoice_number: str,
    invoice_date: date,
    due_date: date,
    lines: Sequence[SupplierInvoiceLineInput],
    description: str | None = None,
    payment_reference: str | None = None,
    supplier_bank_account: str | None = None,
    currency: str = "NOK",
    is_credit_note: bool = False,
    created_by_user_id: int | None = None,
) -> SupplierInvoice:
    """Register an unpaid supplier invoice or supplier credit note onto 2400.

    Posts an immutable purchase voucher in journal ``KJOP``:
    - Invoice: D cost account(s) + D 2710 (when applicable) / K 2400 (with supplier party).
    - Credit note: D 2400 (with supplier party) / K cost account(s) + K 2710.
    """
    cleaned_number = invoice_number.strip()
    if not cleaned_number:
        raise InvalidSupplierInvoiceError("fakturanummer må fylles ut")
    if len(cleaned_number) > 128:
        raise InvalidSupplierInvoiceError("fakturanummeret er for langt")

    cleaned_currency = currency.strip().upper()
    if cleaned_currency != "NOK":
        raise InvalidSupplierInvoiceError(
            f"bare NOK støttes for leverandørfakturaer ennå (fikk {cleaned_currency}). "
            "Regn om til norske kroner først"
        )

    if due_date < invoice_date:
        raise InvalidSupplierInvoiceError("forfallsdato kan ikke være før fakturadato")

    if not lines:
        raise InvalidSupplierInvoiceError("leverandørfakturaen må ha minst én linje")
    if len(lines) > MAX_SUPPLIER_INVOICE_LINES:
        raise InvalidSupplierInvoiceError(
            f"en leverandørfaktura kan ha høyst {MAX_SUPPLIER_INVOICE_LINES} linjer"
        )

    party = await parties.get_party(db, company=company, party_pk=party_id)
    if party.party_type is not PartyType.LEVERANDOR:
        raise NotASupplierError(
            f"«{party.name}» er registrert som kunde, ikke leverandør. "
            "Opprett eller velg en leverandør"
        )

    normalised_account: str | None = None
    if supplier_bank_account is not None and supplier_bank_account.strip():
        normalised_account = bankkonto.validate_bank_account(supplier_bank_account)

    entry_types = [cashflow.get_type(line.type_code) for line in lines]
    for entry_type in entry_types:
        landbruk.require_segment(company, entry_type.segment)
        _check_purchase_type(entry_type, is_credit_note=is_credit_note)

    grosses = [ledger_service._check_gross(line.gross_amount) for line in lines]
    total_gross = sum(grosses, ZERO)

    financial_year = await ledger_service.ensure_financial_year(
        db, company, invoice_date.year, on=invoice_date
    )
    journal = await ledger_service.purchase_journal(db, company)
    accounts = await ledger_service._accounts_for(
        db,
        company,
        [
            (entry_type, line.account_number)
            for entry_type, line in zip(entry_types, lines, strict=True)
        ],
    )
    for required in (PAYABLES_ACCOUNT, INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT):
        if required not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {required}")

    chosen_dimensions = [
        await dimensions.resolve(db, company=company, value_ids=line.dimension_value_ids)
        for line in lines
    ]

    kind_label = "Leverandørkreditnota" if is_credit_note else "Leverandørfaktura"
    default_desc = f"{kind_label} {cleaned_number}, {party.name}"
    voucher_description = ((description or "").strip() or default_desc)[:_DESCRIPTION_LENGTH]

    built_lines: list[TransactionLine] = []
    for entry_type, line_input, gross, dim_values in zip(
        entry_types, lines, grosses, chosen_dimensions, strict=True
    ):
        line_desc = ((line_input.description or "").strip() or voucher_description)[
            :_DESCRIPTION_LENGTH
        ]
        trade_lines = await _purchase_line(
            db,
            company=company,
            entry_type=entry_type,
            invoice_date=invoice_date,
            gross=gross,
            description=line_desc,
            tax_code=line_input.tax_code,
            account_number=line_input.account_number,
            party=party,
            accounts=accounts,
            is_credit_note=is_credit_note,
        )
        if dim_values:
            basis = trade_lines[0]
            for tl in trade_lines:
                if tl is basis or tl.account is basis.account:
                    dimensions.allocate(tl, dim_values)
        built_lines.extend(trade_lines)

    payables_line = TransactionLine(
        account=accounts[PAYABLES_ACCOUNT],
        party=party,
        description=voucher_description,
        debit=total_gross if is_credit_note else ZERO,
        credit=ZERO if is_credit_note else total_gross,
    )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=invoice_date.month,
        transaction_date=invoice_date,
        gl_posting_date=invoice_date,
        description=voucher_description,
        voucher_type=(
            SUPPLIER_CREDIT_NOTE_VOUCHER_TYPE if is_credit_note else SUPPLIER_INVOICE_VOUCHER_TYPE
        ),
        source_document_id=cleaned_number,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = ledger_service._numbered([payables_line, *built_lines])
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    supplier_invoice = SupplierInvoice(
        company_id=company.id,
        party_id=party.id,
        invoice_number=cleaned_number,
        invoice_date=invoice_date,
        due_date=due_date,
        payment_reference=_clean_payment_reference(payment_reference),
        supplier_bank_account=normalised_account,
        currency=cleaned_currency,
        gross_amount=total_gross,
        is_credit_note=is_credit_note,
        description=voucher_description,
        transaction_pk=transaction.id,
        created_by_user_id=created_by_user_id,
    )
    db.add(supplier_invoice)
    await db.flush()
    return await get_supplier_invoice(db, company=company, supplier_invoice_id=supplier_invoice.id)


def lines_of(invoice: SupplierInvoice) -> tuple[SupplierInvoiceLineView, ...]:
    """Read back the cost/basis lines from the supplier invoice's purchase voucher."""
    parts: list[SupplierInvoiceLineView] = []
    for line in sorted(invoice.transaction.lines, key=lambda ln: int(ln.record_id or "0")):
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
            SupplierInvoiceLineView(
                type_code=line.entry_type,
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


async def _payment_accounts(db: AsyncSession, voucher_pks: Sequence[int]) -> dict[int, str]:
    """``{voucher id: the bank/cash account used}`` for supplier payment vouchers."""
    if not voucher_pks:
        return {}
    rows = await db.execute(
        select(TransactionLine.transaction_pk, Account.account_number)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            TransactionLine.transaction_pk.in_(list(voucher_pks)),
            Account.account_number != PAYABLES_ACCOUNT,
        )
    )
    return dict(rows.tuples().all())


async def settlements(
    db: AsyncSession,
    *,
    company: Company,
    invoices: Sequence[SupplierInvoice],
    today: date | None = None,
) -> dict[int, SupplierSettlement]:
    """Derive payment status for ``invoices`` directly from 2400 lines and reversals."""
    if not invoices:
        return {}
    as_of = today or today_in_norway()
    ids = [inv.id for inv in invoices]
    tx_pks = [inv.transaction_pk for inv in invoices]

    reversal_rows = (
        await db.execute(
            select(Transaction.reverses_transaction_pk, Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(tx_pks),
            )
        )
    ).all()
    reversed_tx: dict[int, int] = {
        int(orig): int(rev) for orig, rev in reversal_rows if orig is not None
    }

    rows = (
        await db.execute(
            select(
                TransactionLine.settles_supplier_invoice_pk,
                Transaction.id,
                Transaction.transaction_id,
                Transaction.transaction_date,
                Transaction.reverses_transaction_pk,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.settles_supplier_invoice_pk.in_(ids),
            )
            .order_by(Transaction.transaction_date, Transaction.id)
        )
    ).all()
    reversed_payments = {
        row.reverses_transaction_pk for row in rows if row.reverses_transaction_pk is not None
    }
    standing = [
        row
        for row in rows
        if row.reverses_transaction_pk is None and row.id not in reversed_payments
    ]
    pay_accounts = await _payment_accounts(db, [row.id for row in standing])

    by_id = {inv.id: inv for inv in invoices}
    paid_totals: dict[int, Decimal] = {}
    for row in rows:
        inv = by_id[row.settles_supplier_invoice_pk]
        if inv.is_credit_note:
            moved = (row.credit or ZERO) - (row.debit or ZERO)
        else:
            moved = (row.debit or ZERO) - (row.credit or ZERO)
        paid_totals[inv.id] = paid_totals.get(inv.id, ZERO) + moved

    listed: dict[int, list[SupplierPayment]] = {}
    for row in standing:
        inv = by_id[row.settles_supplier_invoice_pk]
        amount = (
            (row.credit or ZERO) - (row.debit or ZERO)
            if inv.is_credit_note
            else (row.debit or ZERO) - (row.credit or ZERO)
        )
        listed.setdefault(inv.id, []).append(
            SupplierPayment(
                voucher_id=row.id,
                voucher_no=row.transaction_id,
                paid_on=row.transaction_date,
                amount=amount,
                payment_account=pay_accounts.get(row.id, ""),
            )
        )

    result: dict[int, SupplierSettlement] = {}
    for inv in invoices:
        rev_id = reversed_tx.get(inv.transaction_pk)
        paid = paid_totals.get(inv.id, ZERO)
        if rev_id is not None:
            result[inv.id] = SupplierSettlement(
                paid_amount=paid,
                outstanding=ZERO,
                payment_state=SupplierPaymentState.REVERSERT,
                overdue=False,
                reversed_by_voucher_id=rev_id,
                payments=tuple(listed.get(inv.id, ())),
            )
            continue
        outstanding = inv.gross_amount - paid
        if outstanding <= ZERO:
            state = SupplierPaymentState.BETALT
            overdue = False
        elif not inv.is_credit_note and inv.due_date < as_of:
            state = SupplierPaymentState.FORFALT
            overdue = True
        elif paid > ZERO:
            state = SupplierPaymentState.DELVIS_BETALT
            overdue = False
        else:
            state = SupplierPaymentState.UBETALT
            overdue = False
        result[inv.id] = SupplierSettlement(
            paid_amount=paid,
            outstanding=outstanding,
            payment_state=state,
            overdue=overdue,
            reversed_by_voucher_id=None,
            payments=tuple(listed.get(inv.id, ())),
        )
    return result


async def settlement_of(
    db: AsyncSession,
    *,
    company: Company,
    invoice: SupplierInvoice,
    today: date | None = None,
) -> SupplierSettlement:
    return (await settlements(db, company=company, invoices=[invoice], today=today))[invoice.id]


async def register_payment(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice_id: int,
    paid_on: date,
    amount: Decimal,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> tuple[SupplierInvoice, Transaction, SupplierSettlement]:
    """Record a full or partial payment of a supplier invoice (or refund of a credit note)."""
    # Lock the row FOR UPDATE so two concurrent payment requests cannot race
    # past the outstanding check and overpay the invoice.
    locked = await db.scalar(
        select(SupplierInvoice.id)
        .where(
            SupplierInvoice.id == supplier_invoice_id,
            SupplierInvoice.company_id == company.id,
        )
        .with_for_update()
    )
    if locked is None:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")

    invoice = await get_supplier_invoice(
        db, company=company, supplier_invoice_id=supplier_invoice_id
    )
    as_of = today or today_in_norway()
    if paid_on > as_of:
        raise PaymentInFutureError(
            "betalingsdatoen kan ikke ligge fram i tid. Registrer betalingen når pengene har "
            "gått fra kontoen"
        )

    current = await settlement_of(db, company=company, invoice=invoice, today=as_of)
    if current.payment_state is SupplierPaymentState.REVERSERT:
        raise SupplierInvoiceNotPayableError("leverandørfakturaen er reversert og kan ikke betales")
    if current.outstanding <= ZERO:
        raise SupplierInvoiceNotPayableError("leverandørfakturaen er allerede betalt i sin helhet")

    # Enforce company-configured blocking approval rules (fast no-op when none exist).
    from myntos.domain.attestering import service as attestering_service

    await attestering_service.assert_supplier_invoice_approved_for_payment(db, company, invoice)

    gross = ledger_service._check_gross(amount)
    if gross > current.outstanding:
        raise PaymentExceedsOutstandingError(
            f"beløpet ({_kroner(gross)} kr) er høyere enn det som står igjen på "
            f"leverandørfaktura {invoice.invoice_number} ({_kroner(current.outstanding)} kr). "
            "Registrer det som står igjen på fakturaen, og før et eventuelt overskytende beløp "
            "for seg"
        )

    prefix = (
        f"Tilbakebetaling leverandørkreditnota {invoice.invoice_number}, {invoice.party.name}"
        if invoice.is_credit_note
        else f"Betaling leverandørfaktura {invoice.invoice_number}, {invoice.party.name}"
    )
    voucher = await ledger_service.record_supplier_invoice_payment(
        db,
        company=company,
        supplier_invoice_pk=invoice.id,
        party_pk=invoice.party_id,
        occurred_on=paid_on,
        amount=gross,
        description=prefix[:_DESCRIPTION_LENGTH],
        payment_method=payment_method,
        is_credit_note=invoice.is_credit_note,
        created_by_user_id=created_by_user_id,
    )
    updated = await settlement_of(db, company=company, invoice=invoice, today=as_of)
    return invoice, voucher, updated


async def reverse_supplier_invoice(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice_id: int,
    created_by_user_id: int | None = None,
) -> tuple[SupplierInvoice, Transaction, SupplierSettlement]:
    """Reverse an unpaid supplier invoice by posting a reversal in journal KJOP."""
    locked = await db.scalar(
        select(SupplierInvoice.id)
        .where(
            SupplierInvoice.id == supplier_invoice_id,
            SupplierInvoice.company_id == company.id,
        )
        .with_for_update()
    )
    if locked is None:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")

    invoice = await get_supplier_invoice(
        db, company=company, supplier_invoice_id=supplier_invoice_id
    )
    current = await settlement_of(db, company=company, invoice=invoice)
    if current.payment_state is SupplierPaymentState.REVERSERT:
        raise SupplierInvoiceAlreadyReversedError("leverandørfakturaen er allerede reversert")
    if current.payments or current.paid_amount != ZERO:
        raise SupplierInvoiceHasPaymentsError(
            "leverandørfakturaen har registrerte betalinger og kan ikke reverseres før "
            "betalingene er reversert i betalingsregisteret"
        )

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=invoice.transaction_pk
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
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()

    updated = await settlement_of(db, company=company, invoice=invoice)
    return invoice, reversal, updated


async def list_supplier_invoices(
    db: AsyncSession,
    *,
    company: Company,
    status_filter: str | None = None,
    party_id: int | None = None,
    today: date | None = None,
) -> tuple[list[tuple[SupplierInvoice, SupplierSettlement]], PayablesSummary]:
    """List supplier invoices with derived payment state and open-payables summary."""
    query = _supplier_invoice_query().where(SupplierInvoice.company_id == company.id)
    if party_id is not None:
        query = query.where(SupplierInvoice.party_id == party_id)
    all_invoices = list(
        await db.scalars(query.order_by(SupplierInvoice.due_date, SupplierInvoice.id))
    )
    as_of = today or today_in_norway()
    settled = await settlements(db, company=company, invoices=all_invoices, today=as_of)

    unpaid_total = ZERO
    unpaid_count = 0
    overdue_total = ZERO
    overdue_count = 0
    for inv in all_invoices:
        st = settled[inv.id]
        if st.payment_state in (
            SupplierPaymentState.UBETALT,
            SupplierPaymentState.DELVIS_BETALT,
            SupplierPaymentState.FORFALT,
        ):
            unpaid_count += 1
            if inv.is_credit_note:
                unpaid_total -= st.outstanding
            else:
                unpaid_total += st.outstanding
            if st.overdue:
                overdue_count += 1
                overdue_total += st.outstanding

    summary = PayablesSummary(
        unpaid_total=unpaid_total,
        unpaid_count=unpaid_count,
        overdue_total=overdue_total,
        overdue_count=overdue_count,
    )

    open_states = {
        SupplierPaymentState.UBETALT,
        SupplierPaymentState.DELVIS_BETALT,
        SupplierPaymentState.FORFALT,
    }
    filtered: list[tuple[SupplierInvoice, SupplierSettlement]] = []
    for inv in all_invoices:
        st = settled[inv.id]
        if status_filter is None or status_filter == "alle":
            filtered.append((inv, st))
        elif status_filter == "ubetalt":
            if st.payment_state in open_states:
                filtered.append((inv, st))
        elif status_filter == "forfalt":
            if st.payment_state is SupplierPaymentState.FORFALT:
                filtered.append((inv, st))
        elif status_filter == "betalt":
            if st.payment_state is SupplierPaymentState.BETALT:
                filtered.append((inv, st))
        elif status_filter == "reversert":
            if st.payment_state is SupplierPaymentState.REVERSERT:
                filtered.append((inv, st))
        elif (
            status_filter == "delvis_betalt"
            and st.payment_state is SupplierPaymentState.DELVIS_BETALT
        ):
            filtered.append((inv, st))

    if status_filter in ("ubetalt", "forfalt", "delvis_betalt"):
        filtered.sort(key=lambda pair: (pair[0].due_date, pair[0].id))
    else:
        filtered.sort(key=lambda pair: (pair[0].invoice_date, pair[0].id), reverse=True)

    return filtered, summary


async def open_supplier_invoices(
    db: AsyncSession, *, company: Company, today: date | None = None
) -> list[tuple[SupplierInvoice, SupplierSettlement]]:
    """All unpaid/partially-paid non-credit-note supplier invoices, for bank matching."""
    rows, _ = await list_supplier_invoices(
        db, company=company, status_filter="ubetalt", today=today
    )
    return [(inv, st) for inv, st in rows if not inv.is_credit_note and st.outstanding > ZERO]


async def supplier_invoice_ids_by_voucher(
    db: AsyncSession, *, company: Company, voucher_pks: Sequence[int]
) -> dict[int, int]:
    """``{transaction_pk: supplier_invoice.id}`` for linking mottatt records to AP."""
    wanted = [pk for pk in voucher_pks if pk is not None]
    if not wanted:
        return {}
    rows = await db.execute(
        select(SupplierInvoice.transaction_pk, SupplierInvoice.id).where(
            SupplierInvoice.company_id == company.id,
            SupplierInvoice.transaction_pk.in_(wanted),
        )
    )
    return {int(tx_pk): int(inv_id) for tx_pk, inv_id in rows}
