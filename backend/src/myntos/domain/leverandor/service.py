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

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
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
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    SUPPLIER_CREDIT_NOTE_VOUCHER_TYPE,
    SUPPLIER_INVOICE_VOUCHER_TYPE,
    SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import (
    CashFlowTypeNotAllowedError,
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
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor.errors import (
    CreditNoteHasOffsetApplicationsError,
    DuplicateSupplierInvoiceError,
    InvalidSupplierInvoiceError,
    NotASupplierError,
    SupplierInvoiceAlreadyReversedError,
    SupplierInvoiceHasPaymentsError,
    SupplierInvoiceNotFoundError,
    SupplierInvoiceNotPayableError,
)
from myntos.domain.leverandor.models import (
    SupplierCreditNoteApplication,
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.leverandor.settlements import (
    SupplierPaymentState as SupplierPaymentState,
)
from myntos.domain.leverandor.settlements import (
    SupplierSettlement as SupplierSettlement,
)
from myntos.domain.leverandor.settlements import (
    _signed_inv_amount as _signed_inv_amount,
)
from myntos.domain.leverandor.settlements import (
    document_totals_of as document_totals_of,
)
from myntos.domain.leverandor.settlements import (
    effective_nok_gross as effective_nok_gross,
)
from myntos.domain.leverandor.settlements import (
    get_supplier_invoice as get_supplier_invoice,
)
from myntos.domain.leverandor.settlements import (
    lines_of as lines_of,
)
from myntos.domain.leverandor.settlements import (
    list_supplier_invoices as list_supplier_invoices,
)
from myntos.domain.leverandor.settlements import (
    open_supplier_invoices as open_supplier_invoices,
)
from myntos.domain.leverandor.settlements import (
    settlement_of as settlement_of,
)
from myntos.domain.leverandor.settlements import (
    settlements as settlements,
)
from myntos.domain.leverandor.settlements import (
    supplier_invoice_ids_by_voucher as supplier_invoice_ids_by_voucher,
)
from myntos.domain.leverandor.settlements import (
    today_in_norway as today_in_norway,
)

_DESCRIPTION_LENGTH = 255
MAX_SUPPLIER_INVOICE_LINES = 40
_RATE_SCALE = Decimal("0.000001")
_EXCHANGE_RATE_MIN_EXPONENT = -6


@dataclass(frozen=True)
class SupplierInvoiceLineInput:
    """One cost line on a supplier invoice or supplier credit note."""

    type_code: str
    gross_amount: Decimal
    tax_code: str | None = None
    account_number: str | None = None
    description: str | None = None
    dimension_value_ids: tuple[int, ...] = ()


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


async def _find_active_duplicate_invoice(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int,
    invoice_number: str,
    is_credit_note: bool,
) -> tuple[SupplierInvoice, str] | None:
    """Return an active (non-reversed) supplier invoice matching ``(company, party, number)``.

    Comparison is trimmed and Unicode case-insensitive (``casefold``) in Python
    so Norwegian characters (Æ/Ø/Å) match identically on SQLite and PostgreSQL.
    Reversed invoices are excluded so a supplier invoice reversed due to an
    entry mistake can be registered again with the same number.
    """
    target = invoice_number.strip().casefold()
    candidates = list(
        await db.scalars(
            select(SupplierInvoice)
            .options(selectinload(SupplierInvoice.transaction))
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.party_id == party_id,
                SupplierInvoice.is_credit_note.is_(is_credit_note),
            )
            .order_by(SupplierInvoice.id.desc())
        )
    )
    matches = [row for row in candidates if row.invoice_number.strip().casefold() == target]
    if not matches:
        return None
    tx_pks = [row.transaction_pk for row in matches]
    reversed_pks = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(tx_pks),
            )
        )
    )
    for row in matches:
        if row.transaction_pk not in reversed_pks:
            voucher_no = row.transaction.transaction_id if row.transaction is not None else ""
            return row, voucher_no
    return None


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
    allow_duplicate: bool = False,
    created_by_user_id: int | None = None,
) -> SupplierInvoice:
    """Register an unpaid supplier invoice or supplier credit note onto 2400.

    Refuses accidental duplicate registration of the same
    ``(company_id, party_id, invoice_number)`` (trimmed, case-insensitive,
    excluding reversed invoices) with :class:`DuplicateSupplierInvoiceError`
    unless ``allow_duplicate=True`` is explicitly passed.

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

    if not allow_duplicate:
        # Lock the supplier row so concurrent submissions with the same invoice
        # number serialize instead of both passing the duplicate check.
        await db.execute(
            select(Party.id)
            .where(Party.id == party.id, Party.company_id == company.id)
            .with_for_update()
        )
        duplicate = await _find_active_duplicate_invoice(
            db,
            company=company,
            party_id=party.id,
            invoice_number=cleaned_number,
            is_credit_note=is_credit_note,
        )
        if duplicate is not None:
            _, existing_voucher_no = duplicate
            doc_label = "leverandørkreditnota" if is_credit_note else "leverandørfaktura"
            voucher_note = f" (bilag {existing_voucher_no})" if existing_voucher_no else ""
            raise DuplicateSupplierInvoiceError(
                f"{doc_label} {cleaned_number} fra {party.name} er allerede registrert"
                f"{voucher_note}. Kontroller at den ikke føres dobbelt, eller bekreft "
                "duplikat for å registrere likevel"
            )

    normalised_account: str | None = None
    if supplier_bank_account is not None and supplier_bank_account.strip():
        normalised_account = bankkonto.validate_bank_account(supplier_bank_account)

    entry_types = [cashflow.get_type(line.type_code) for line in lines]
    for entry_type in entry_types:
        landbruk.require_segment(company, entry_type.segment)
        if (
            entry_type.code == cashflow.PRIVATE_WITHDRAWAL_TYPE_CODE
            and not cashflow.allows_private_withdrawal(company.organisation_form)
        ):
            raise CashFlowTypeNotAllowedError(
                cashflow.private_withdrawal_refusal_message(company.organisation_form)
            )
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


async def reverse_supplier_invoice(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice_id: int,
    created_by_user_id: int | None = None,
) -> tuple[SupplierInvoice, Transaction, SupplierSettlement]:
    """Reverse a supplier invoice by posting a reversal in journal KJOP.

    Refuses if any ordinary bank/cash payment stands against the invoice. When
    the only standing settlement voucher(s) are prepayment applications
    (``SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE``, such as the automatic
    prepaid offset booked from an incoming EHF carrying ``PrepaidAmount``),
    those settlement vouchers and any linked :class:`SupplierPrepaymentApplication`
    records are reversed atomically in the same transaction so the user is never
    deadlocked between the bill and the payment register.
    """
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

    has_active_cn_offset = await db.scalar(
        select(SupplierCreditNoteApplication.id)
        .where(
            SupplierCreditNoteApplication.company_id == company.id,
            SupplierCreditNoteApplication.reversed_by_voucher_id.is_(None),
            or_(
                SupplierCreditNoteApplication.credit_note_id == invoice.id,
                SupplierCreditNoteApplication.supplier_invoice_id == invoice.id,
            ),
        )
        .limit(1)
    )
    if has_active_cn_offset is not None:
        if invoice.is_credit_note:
            raise CreditNoteHasOffsetApplicationsError(
                "leverandørkreditnotaen er avregnet mot en eller flere leverandørfakturaer. "
                "Reverser avregningene først før kreditnotaen kan reverseres"
            )
        raise CreditNoteHasOffsetApplicationsError(
            "leverandørfakturaen er avregnet mot en eller flere leverandørkreditnotaer. "
            "Reverser avregningene først før fakturaen kan reverseres"
        )

    auto_prepayment_voucher_ids: list[int] = []
    if current.payments or current.paid_amount != ZERO:
        if not current.payments:
            raise SupplierInvoiceHasPaymentsError(
                "leverandørfakturaen har registrerte betalinger og kan ikke reverseres før "
                "betalingene er reversert i betalingsregisteret"
            )
        payment_ids = [p.voucher_id for p in current.payments]
        tx_rows = (
            await db.execute(
                select(Transaction.id, Transaction.voucher_type)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(Journal.company_id == company.id, Transaction.id.in_(payment_ids))
            )
        ).all()
        types_by_id = {int(tx_id): vtype for tx_id, vtype in tx_rows}
        all_prepayment_apps = len(types_by_id) == len(set(payment_ids)) and all(
            vtype == SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE for vtype in types_by_id.values()
        )
        if not all_prepayment_apps:
            raise SupplierInvoiceHasPaymentsError(
                "leverandørfakturaen har registrerte betalinger og kan ikke reverseres før "
                "betalingene er reversert i betalingsregisteret"
            )
        auto_prepayment_voucher_ids = list(dict.fromkeys(payment_ids))

    # Lock all linked SupplierPrepayment and SupplierPrepaymentApplication rows
    # in ascending ID order BEFORE acquiring Journal(KJOP) via _next_voucher_number
    # so the lock order matches apply_prepayment and reverse_application:
    # SupplierInvoice -> SupplierPrepayment (ASC) -> SupplierPrepaymentApplication (ASC) -> Journal.
    apps_by_voucher: dict[int, list[SupplierPrepaymentApplication]] = {}
    if auto_prepayment_voucher_ids:
        linked_prepayment_ids = sorted(
            {
                int(pid)
                for pid in await db.scalars(
                    select(SupplierPrepaymentApplication.prepayment_id).where(
                        SupplierPrepaymentApplication.company_id == company.id,
                        SupplierPrepaymentApplication.supplier_invoice_id == invoice.id,
                        SupplierPrepaymentApplication.voucher_id.in_(auto_prepayment_voucher_ids),
                        SupplierPrepaymentApplication.reversed_by_voucher_id.is_(None),
                    )
                )
            }
        )
        if linked_prepayment_ids:
            await db.execute(
                select(SupplierPrepayment.id)
                .where(
                    SupplierPrepayment.company_id == company.id,
                    SupplierPrepayment.id.in_(linked_prepayment_ids),
                )
                .order_by(SupplierPrepayment.id.asc())
                .with_for_update()
            )
        locked_linked_apps = list(
            await db.scalars(
                select(SupplierPrepaymentApplication)
                .where(
                    SupplierPrepaymentApplication.company_id == company.id,
                    SupplierPrepaymentApplication.supplier_invoice_id == invoice.id,
                    SupplierPrepaymentApplication.voucher_id.in_(auto_prepayment_voucher_ids),
                    SupplierPrepaymentApplication.reversed_by_voucher_id.is_(None),
                )
                .order_by(SupplierPrepaymentApplication.id.asc())
                .with_for_update()
            )
        )
        for linked_app in locked_linked_apps:
            apps_by_voucher.setdefault(linked_app.voucher_id, []).append(linked_app)

    # Reverse any automatic/linked prepayment application settlement vouchers first
    # inside the same transaction so 2400 and 1480/1570 zero out cleanly.
    for prep_voucher_id in auto_prepayment_voucher_ids:
        prep_orig = await ledger_service.get_voucher(
            db, company=company, voucher_pk=prep_voucher_id
        )
        prep_fy = await ledger_service.ensure_financial_year(
            db, company, prep_orig.financial_year, on=prep_orig.gl_posting_date
        )
        prep_rev = posting.build_reversal(
            prep_orig,
            transaction_id=await ledger_service._next_voucher_number(
                db, prep_orig.journal_id, prep_fy.year
            ),
            gl_posting_date=prep_orig.gl_posting_date,
            period=prep_orig.period,
            financial_year=prep_fy.year,
            description=f"Reversering av forskuddsavregning ({prep_orig.transaction_id})",
        )
        prep_rev.reverses_transaction_pk = prep_orig.id
        prep_rev.created_by_user_id = created_by_user_id
        posting.post(prep_rev)
        db.add(prep_rev)
        await db.flush()

        linked_apps = apps_by_voucher.get(prep_orig.id, [])
        for linked_app in linked_apps:
            linked_app.reversed_by_voucher_id = prep_rev.id
        if linked_apps:
            await db.flush()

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


async def resolve_payables_account(db: AsyncSession, company: Company) -> Account:
    """Return ``company``'s 2400 Leverandørgjeld account, or raise :class:`ChartIncompleteError`."""
    account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == PAYABLES_ACCOUNT
        )
    )
    if account is None:
        raise ChartIncompleteError(f"kontoplanen mangler konto {PAYABLES_ACCOUNT}")
    return account
