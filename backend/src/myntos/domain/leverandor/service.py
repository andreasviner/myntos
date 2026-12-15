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
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.faktura.errors import (
    InvalidExchangeRateError,
    PaymentExceedsOutstandingError,
    PaymentInFutureError,
    UnsupportedCurrencyError,
)
from myntos.domain.faktura.models import SUPPORTED_CURRENCIES
from myntos.domain.faktura.service import lookup_exchange_rate
from myntos.domain.faktura.totals import allocate_amount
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
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    SUPPLIER_CREDIT_NOTE_VOUCHER_TYPE,
    SUPPLIER_INVOICE_VOUCHER_TYPE,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InvalidAmountError,
    TaxCodeNotAllowedError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PAYMENT_ACCOUNTS, PaymentMethod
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
_RATE_SCALE = Decimal("0.000001")
_EXCHANGE_RATE_MIN_EXPONENT = -6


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
    currency_amount: Decimal | None = None


@dataclass(frozen=True)
class SupplierPayment:
    """One standing payment (or credit-note refund) against a supplier invoice."""

    voucher_id: int
    voucher_no: str
    paid_on: date
    # Settled amount in the invoice's currency (NOK for NOK bills, foreign for FX bills).
    amount: Decimal
    payment_account: str
    # Actual NOK leaving (or entering for credit note) 1920/1900.
    paid_nok: Decimal = ZERO
    # Carrying NOK relieved off 2400 Leverandørgjeld.
    settled_nok: Decimal = ZERO
    # Realized FX difference in NOK: > 0 = gain (Cr 8060), < 0 = loss (Dr 8160).
    fx_gain_loss: Decimal = ZERO


@dataclass(frozen=True)
class SupplierSettlement:
    """Derived payment state of a supplier invoice."""

    paid_amount: Decimal
    outstanding: Decimal
    payment_state: SupplierPaymentState
    overdue: bool
    reversed_by_voucher_id: int | None
    payments: tuple[SupplierPayment, ...]
    paid_nok: Decimal = ZERO
    outstanding_nok: Decimal = ZERO


@dataclass
class _PaymentVoucherBreakdown:
    payment_account: str = ""
    paid_nok: Decimal = ZERO
    fx_gain_loss: Decimal = ZERO


@dataclass(frozen=True)
class PayablesSummary:
    """Headline figures for open supplier payables, always restated in NOK."""

    unpaid_total: Decimal
    unpaid_count: int
    overdue_total: Decimal
    overdue_count: int


def today_in_norway() -> date:
    return datetime.now(_OSLO).date()


def _format_money(currency: str, value: Decimal) -> str:
    if currency == "NOK":
        return f"{_kroner(value)} kr"
    return f"{currency} {_kroner(value)}"


def _validate_currency(currency: str) -> str:
    cleaned = currency.strip().upper()
    if len(cleaned) != 3 or cleaned not in SUPPORTED_CURRENCIES:
        raise UnsupportedCurrencyError(
            f"valutaen {currency!r} støttes ikke. Oppgi en gyldig ISO-4217-valutakode "
            "(for eksempel NOK, EUR, USD, GBP, SEK, DKK eller CHF)"
        )
    return cleaned


def _validate_exchange_rate(exchange_rate: Decimal) -> Decimal:
    if not isinstance(exchange_rate, Decimal):  # pragma: no cover - pydantic coerces first
        raise InvalidExchangeRateError("valutakurs må være et tall")
    exponent = exchange_rate.as_tuple().exponent
    if not isinstance(exponent, int) or not exchange_rate.is_finite():
        raise InvalidExchangeRateError("valutakurs er ikke et gyldig tall")
    if exponent < _EXCHANGE_RATE_MIN_EXPONENT:
        raise InvalidExchangeRateError("valutakurs kan ha maksimalt 6 desimaler")
    if exchange_rate <= ZERO:
        raise InvalidExchangeRateError("valutakurs må være større enn null")
    return exchange_rate.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP)


async def _resolve_exchange_rate(
    currency: str,
    *,
    invoice_date: date,
    exchange_rate: Decimal | None,
    exchange_rate_date: date | None,
) -> tuple[Decimal, date | None]:
    """Return ``(nok_per_unit, quoted_on)`` for registering a supplier invoice."""
    if currency == "NOK":
        if exchange_rate is not None and exchange_rate != Decimal("1"):
            raise InvalidExchangeRateError("valutakurs må være 1 for leverandørfakturaer i NOK")
        return Decimal("1.000000"), None
    if exchange_rate is not None:
        return _validate_exchange_rate(exchange_rate), exchange_rate_date or invoice_date
    fetched = await lookup_exchange_rate(currency, on=exchange_rate_date or invoice_date)
    return fetched.kroner_per_unit.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP), fetched.quoted_on


def effective_nok_gross(invoice: SupplierInvoice) -> Decimal:
    """Carrying NOK gross amount on 2400, falling back to ``gross_amount`` for legacy NOK rows."""
    if invoice.currency == "NOK" and invoice.nok_gross_total == ZERO:
        return invoice.gross_amount
    return invoice.nok_gross_total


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
    currency_code: str = "NOK",
    foreign_gross: Decimal | None = None,
    exchange_rate: Decimal | None = None,
) -> tuple[list[TransactionLine], Decimal, Decimal]:
    """Build basis + VAT ledger lines in NOK for one supplier invoice or credit note line.

    Returns ``(lines, line_nok_net, line_nok_vat)`` and populates SAF-T foreign
    currency metadata on the basis/cost line when ``currency_code != "NOK"``.
    """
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
    allowed = vatstatus.allowed_tax_codes_on(company, invoice_date)
    if allowed is not None and code not in allowed:
        reason = vatstatus.code_refusal_reason(company, code, invoice_date)
        suffix = (
            ""
            if company.orgnr is None or code == vatstatus.OUTSIDE_VAT_ACT_CODE
            else ". Bruk kode 0, så føres hele beløpet"
        )
        raise TaxCodeNotAllowedError(f"{reason}{suffix}")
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
        reported_nok_net = ZERO
    elif reverse_charge:
        net = gross
        vat = posting.compute_tax(gross, rate)
        reported_nok_net = net
    else:
        net, vat = posting.split_gross(gross, rate)
        if net == ZERO:
            net, vat = gross, ZERO
        reported_nok_net = net

    is_foreign = currency_code != "NOK" and foreign_gross is not None and exchange_rate is not None
    foreign_basis: Decimal | None = None
    if is_foreign and foreign_gross is not None:
        if vat_only or reverse_charge or rate == ZERO:
            foreign_basis = foreign_gross
        else:
            f_net, _ = posting.split_gross(foreign_gross, rate)
            foreign_basis = f_net if f_net > ZERO else foreign_gross

    basis_line = TransactionLine(
        account=accounts[INPUT_VAT_ACCOUNT] if vat_only else basis_account,
        party=party,
        description=description,
        debit=ZERO if is_credit_note else net,
        credit=net if is_credit_note else ZERO,
        entry_type=entry_type.code,
        currency_code=currency_code if is_foreign else "NOK",
        currency_amount=foreign_basis if is_foreign else None,
        exchange_rate=exchange_rate if is_foreign else None,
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
    return lines, reported_nok_net, vat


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
    exchange_rate: Decimal | None = None,
    exchange_rate_date: date | None = None,
    is_credit_note: bool = False,
    created_by_user_id: int | None = None,
) -> SupplierInvoice:
    """Register an unpaid supplier invoice or supplier credit note onto 2400.

    Supports both NOK and ISO 4217 foreign currencies (EUR, USD, GBP, SEK, DKK,
    etc.). For foreign currencies, Norges Bank's midkurs on ``invoice_date``
    (or ``exchange_rate_date``) is fetched automatically unless an explicit
    ``exchange_rate`` is supplied.

    Posts an immutable purchase voucher in journal ``KJOP`` in NOK with SAF-T
    foreign-currency metadata on account ``2400`` and cost lines:
    - Invoice: D cost account(s) + D 2710 (when applicable) / K 2400 (with supplier party).
    - Credit note: D 2400 (with supplier party) / K cost account(s) + K 2710.
    """
    cleaned_number = invoice_number.strip()
    if not cleaned_number:
        raise InvalidSupplierInvoiceError("fakturanummer må fylles ut")
    if len(cleaned_number) > 128:
        raise InvalidSupplierInvoiceError("fakturanummeret er for langt")

    cleaned_currency = _validate_currency(currency)
    is_foreign = cleaned_currency != "NOK"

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

    foreign_grosses = [ledger_service._check_gross(line.gross_amount) for line in lines]
    total_foreign_gross = sum(foreign_grosses, ZERO)

    resolved_rate, resolved_rate_date = await _resolve_exchange_rate(
        cleaned_currency,
        invoice_date=invoice_date,
        exchange_rate=exchange_rate,
        exchange_rate_date=exchange_rate_date,
    )
    if is_foreign:
        total_nok_gross = quantize_money(total_foreign_gross * resolved_rate)
        if total_nok_gross <= ZERO:
            raise InvalidAmountError("omregnet beløp i NOK må være større enn null")
        nok_grosses = allocate_amount(total_nok_gross, foreign_grosses)
    else:
        total_nok_gross = total_foreign_gross
        nok_grosses = foreign_grosses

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
    nok_net_total = ZERO
    nok_vat_total = ZERO
    for entry_type, line_input, foreign_gross, nok_gross, dim_values in zip(
        entry_types, lines, foreign_grosses, nok_grosses, chosen_dimensions, strict=True
    ):
        line_desc = ((line_input.description or "").strip() or voucher_description)[
            :_DESCRIPTION_LENGTH
        ]
        trade_lines, line_nok_net, line_nok_vat = await _purchase_line(
            db,
            company=company,
            entry_type=entry_type,
            invoice_date=invoice_date,
            gross=nok_gross,
            description=line_desc,
            tax_code=line_input.tax_code,
            account_number=line_input.account_number,
            party=party,
            accounts=accounts,
            is_credit_note=is_credit_note,
            currency_code=cleaned_currency,
            foreign_gross=foreign_gross if is_foreign else None,
            exchange_rate=resolved_rate if is_foreign else None,
        )
        nok_net_total += line_nok_net
        nok_vat_total += line_nok_vat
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
        debit=total_nok_gross if is_credit_note else ZERO,
        credit=ZERO if is_credit_note else total_nok_gross,
        currency_code=cleaned_currency,
        currency_amount=total_foreign_gross if is_foreign else None,
        exchange_rate=resolved_rate if is_foreign else None,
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
        gross_amount=total_foreign_gross,
        exchange_rate=resolved_rate,
        exchange_rate_date=resolved_rate_date,
        nok_net_total=nok_net_total,
        nok_vat_total=nok_vat_total,
        nok_gross_total=total_nok_gross,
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
                currency_amount=line.currency_amount,
            )
        )
    return tuple(parts)


def document_totals_of(invoice: SupplierInvoice) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(net_total, vat_total, gross_total)`` in the invoice's billing currency."""
    if invoice.currency == "NOK":
        if invoice.nok_gross_total > ZERO:
            return invoice.nok_net_total, invoice.nok_vat_total, invoice.gross_amount
        line_views = lines_of(invoice)
        net_nok = sum((ln.net_amount for ln in line_views), ZERO)
        vat_nok = sum((ln.vat_amount for ln in line_views), ZERO)
        return net_nok, vat_nok, invoice.gross_amount

    net_foreign = ZERO
    for line in invoice.transaction.lines:
        if line.entry_type is None:
            continue
        code = line.tax_code.code if line.tax_code is not None else None
        seed = TAX_CODES_BY_CODE.get(code) if code is not None else None
        if seed is not None and seed.vat_only:
            continue
        if line.currency_amount is not None:
            net_foreign += line.currency_amount
    vat_foreign = max(ZERO, invoice.gross_amount - net_foreign)
    return net_foreign, vat_foreign, invoice.gross_amount


def _signed_inv_amount(
    invoice: SupplierInvoice,
    *,
    debit: Decimal,
    credit: Decimal,
    currency_code: str | None,
    currency_amount: Decimal | None,
) -> Decimal:
    """Resolve signed settled amount in ``invoice.currency`` (reversal-safe)."""
    nok_signed = (credit - debit) if invoice.is_credit_note else (debit - credit)
    if invoice.currency == "NOK":
        return nok_signed
    if currency_amount is not None and currency_code == invoice.currency:
        positive = (credit > debit) if invoice.is_credit_note else (debit > credit)
        return currency_amount if positive else -currency_amount
    rate = invoice.exchange_rate if invoice.exchange_rate > ZERO else Decimal("1")
    return quantize_money(nok_signed / rate)


async def _voucher_breakdowns(
    db: AsyncSession, voucher_pks: Sequence[int]
) -> dict[int, _PaymentVoucherBreakdown]:
    """Read bank/cash (or prepayment) account, actual NOK cash movement, and FX gain/loss."""
    if not voucher_pks:
        return {}
    rows = await db.execute(
        select(
            TransactionLine.transaction_pk,
            Account.account_number,
            TransactionLine.debit,
            TransactionLine.credit,
        )
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            TransactionLine.transaction_pk.in_(list(voucher_pks)),
            Account.account_number != PAYABLES_ACCOUNT,
        )
    )
    found: dict[int, _PaymentVoucherBreakdown] = {}
    for voucher_pk, account_number, raw_debit, raw_credit in rows.all():
        debit = raw_debit or ZERO
        credit = raw_credit or ZERO
        entry = found.setdefault(voucher_pk, _PaymentVoucherBreakdown())
        if account_number == FX_GAIN_ACCOUNT:
            entry.fx_gain_loss += credit - debit
        elif account_number == FX_LOSS_ACCOUNT:
            entry.fx_gain_loss -= debit - credit
        elif account_number in PAYMENT_ACCOUNTS or not entry.payment_account:
            entry.payment_account = account_number
            entry.paid_nok = credit if credit > ZERO else debit
    return found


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
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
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
    breakdowns = await _voucher_breakdowns(db, [row.id for row in standing])

    by_id = {inv.id: inv for inv in invoices}
    paid_totals: dict[int, Decimal] = {}
    paid_nok_totals: dict[int, Decimal] = {}
    for row in rows:
        inv = by_id[row.settles_supplier_invoice_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        moved_nok = (credit - debit) if inv.is_credit_note else (debit - credit)
        moved_doc = _signed_inv_amount(
            inv,
            debit=debit,
            credit=credit,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
        )
        paid_nok_totals[inv.id] = paid_nok_totals.get(inv.id, ZERO) + moved_nok
        paid_totals[inv.id] = paid_totals.get(inv.id, ZERO) + moved_doc

    listed: dict[int, list[SupplierPayment]] = {}
    for row in standing:
        inv = by_id[row.settles_supplier_invoice_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        settled_nok = (credit - debit) if inv.is_credit_note else (debit - credit)
        settled_doc = _signed_inv_amount(
            inv,
            debit=debit,
            credit=credit,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
        )
        detail = breakdowns.get(row.id)
        listed.setdefault(inv.id, []).append(
            SupplierPayment(
                voucher_id=row.id,
                voucher_no=row.transaction_id,
                paid_on=row.transaction_date,
                amount=settled_doc,
                payment_account=detail.payment_account if detail is not None else "",
                paid_nok=detail.paid_nok if detail is not None else settled_nok,
                settled_nok=settled_nok,
                fx_gain_loss=detail.fx_gain_loss if detail is not None else ZERO,
            )
        )

    result: dict[int, SupplierSettlement] = {}
    for inv in invoices:
        rev_id = reversed_tx.get(inv.transaction_pk)
        paid = paid_totals.get(inv.id, ZERO)
        paid_nok = paid_nok_totals.get(inv.id, ZERO)
        if rev_id is not None:
            result[inv.id] = SupplierSettlement(
                paid_amount=paid,
                outstanding=ZERO,
                payment_state=SupplierPaymentState.REVERSERT,
                overdue=False,
                reversed_by_voucher_id=rev_id,
                payments=tuple(listed.get(inv.id, ())),
                paid_nok=paid_nok,
                outstanding_nok=ZERO,
            )
            continue
        outstanding = inv.gross_amount - paid
        outstanding_nok = effective_nok_gross(inv) - paid_nok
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
            paid_nok=paid_nok,
            outstanding_nok=outstanding_nok,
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
    payment_account_number: str | None = None,
    nok_paid_amount: Decimal | None = None,
    payment_exchange_rate: Decimal | None = None,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> tuple[SupplierInvoice, Transaction, SupplierSettlement]:
    """Record a full or partial payment of a supplier invoice (or refund of a credit note).

    ``amount`` is in the invoice's currency (NOK for NOK bills, foreign currency
    for FX bills). For foreign-currency bills, supply ``nok_paid_amount`` (the
    actual NOK charged by the bank) or ``payment_exchange_rate`` to book realized
    FX gain to ``8060 Valutagevinst`` (Cr, VAT-free) or loss to ``8160 Valutatap``
    (Dr, VAT-free). On final settlement, exact remaining NOK on ``2400`` is
    relieved so the payable zeroes cleanly without rounding dust.
    """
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
            f"beløpet ({_format_money(invoice.currency, gross)}) er høyere enn det som står igjen "
            f"på leverandørfaktura {invoice.invoice_number} "
            f"({_format_money(invoice.currency, current.outstanding)}). "
            "Registrer det som står igjen på fakturaen, og før et eventuelt overskytende beløp "
            "for seg"
        )

    is_foreign = invoice.currency != "NOK"
    if not is_foreign:
        if nok_paid_amount is not None:
            checked_nok = ledger_service._check_gross(nok_paid_amount)
            if checked_nok != gross:
                raise InvalidAmountError(
                    "beløp og betalt beløp i NOK må være like for en leverandørfaktura i NOK"
                )
        if payment_exchange_rate is not None and payment_exchange_rate != Decimal("1"):
            raise InvalidExchangeRateError("valutakurs må være 1 for leverandørfakturaer i NOK")
        actual_paid_nok = gross
        settled_nok = gross
        fx_gain_loss_nok = ZERO
    else:
        if gross == current.outstanding:
            # Final settlement relieves the exact remaining NOK carrying value
            # on 2400 so prior partial-payment rounding never leaves dust.
            settled_nok = current.outstanding_nok
        else:
            # Reserve at least 1 øre on 2400 while foreign balance remains so a
            # partial payment cannot exhaust NOK carrying value and strand the
            # final settlement.
            max_partial_nok = (
                current.outstanding_nok - Decimal("0.01")
                if current.outstanding_nok > Decimal("0.01")
                else current.outstanding_nok
            )
            settled_nok = min(quantize_money(gross * invoice.exchange_rate), max_partial_nok)
            if settled_nok <= ZERO and current.outstanding_nok > ZERO:
                settled_nok = min(Decimal("0.01"), current.outstanding_nok)

        if nok_paid_amount is not None:
            actual_paid_nok = ledger_service._check_gross(nok_paid_amount)
            if payment_exchange_rate is not None:
                _validate_exchange_rate(payment_exchange_rate)
        elif payment_exchange_rate is not None:
            pay_rate = _validate_exchange_rate(payment_exchange_rate)
            actual_paid_nok = quantize_money(gross * pay_rate)
            if actual_paid_nok <= ZERO:
                raise InvalidAmountError("betalt beløp i NOK må være større enn null")
        else:
            actual_paid_nok = settled_nok

        if invoice.is_credit_note:
            fx_gain_loss_nok = actual_paid_nok - settled_nok
        else:
            fx_gain_loss_nok = settled_nok - actual_paid_nok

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
        amount=actual_paid_nok,
        settled_payable_nok=settled_nok,
        fx_gain_loss_nok=fx_gain_loss_nok,
        currency_code=invoice.currency,
        currency_amount=gross if is_foreign else None,
        exchange_rate=invoice.exchange_rate if is_foreign else None,
        description=prefix[:_DESCRIPTION_LENGTH],
        payment_method=payment_method,
        payment_account_number=payment_account_number,
        is_credit_note=invoice.is_credit_note,
        created_by_user_id=created_by_user_id,
    )
    updated = await settlement_of(db, company=company, invoice=invoice, today=as_of)
    return invoice, voucher, updated


pay_supplier_invoice = register_payment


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
    fra: date | None = None,
    til: date | None = None,
    sok: str | None = None,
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
                unpaid_total -= st.outstanding_nok
            else:
                unpaid_total += st.outstanding_nok
            if st.overdue:
                overdue_count += 1
                overdue_total += st.outstanding_nok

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
    needle = sok.strip().casefold() if sok and sok.strip() else None
    filtered: list[tuple[SupplierInvoice, SupplierSettlement]] = []
    for inv in all_invoices:
        if fra is not None and inv.invoice_date < fra:
            continue
        if til is not None and inv.invoice_date > til:
            continue
        if needle is not None:
            haystack = (
                inv.invoice_number,
                inv.payment_reference or "",
                inv.party.name if inv.party is not None else "",
                inv.description,
            )
            if not any(needle in value.casefold() for value in haystack):
                continue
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
