"""Journals, account/VAT resolution, trade allocation, and voucher queries."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.brand import brand_name
from myntos.domain.ledger import cashflow, dimensions, kontoplan, landbruk, posting, vatstatus
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    CASH_JOURNAL_DESCRIPTION,
    CASH_JOURNAL_ID,
    CASH_JOURNAL_TYPE,
    CREDIT_CARD_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    EMPLOYEE_GIFT_ACCOUNT,
    EXEMPT_SALES_ACCOUNT,
    GIFT_DEDUCTIBLE_ACCOUNT,
    GIFT_NONDEDUCTIBLE_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    LANDBRUK_ACCOUNTS_BY_NUMBER,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    PURCHASE_JOURNAL_DESCRIPTION,
    PURCHASE_JOURNAL_ID,
    PURCHASE_JOURNAL_TYPE,
    RECEIVABLES_ACCOUNT,
    REPRESENTATION_DEDUCTIBLE_ACCOUNT,
    REPRESENTATION_NONDEDUCTIBLE_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    TAX_CODES_BY_CODE,
    TAX_PAYABLE_ACCOUNT,
    SeedTaxCode,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    ChartIncompleteError,
    InactiveAccountError,
    InvalidAccountNumberError,
    InvalidAmountError,
    TaxCodeNotAllowedError,
    UnknownTaxCodeError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionValue,
    Journal,
    Party,
    TaxCode,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.mva.codes import CodeKind, kind_of

from ._common import _MAX_PG_INT32, ZERO, PaymentMethod

# --- Recording a payment --------------------------------------------------------


async def _cash_journal(db: AsyncSession, company: Company) -> Journal:
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        # A company created before the register existed, or one built by hand.
        journal = Journal(
            company_id=company.id,
            journal_id=CASH_JOURNAL_ID,
            description=CASH_JOURNAL_DESCRIPTION,
            journal_type=CASH_JOURNAL_TYPE,
        )
        try:
            async with db.begin_nested():
                db.add(journal)
                await db.flush()
        except IntegrityError:
            journal = await db.scalar(stmt.execution_options(populate_existing=True))
            if journal is None:
                raise
    return journal


async def purchase_journal(db: AsyncSession, company: Company) -> Journal:
    """The company's purchase journal (KJOP) for supplier invoices, created on demand."""
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == PURCHASE_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=PURCHASE_JOURNAL_ID,
            description=PURCHASE_JOURNAL_DESCRIPTION,
            journal_type=PURCHASE_JOURNAL_TYPE,
        )
        try:
            async with db.begin_nested():
                db.add(journal)
                await db.flush()
        except IntegrityError:
            journal = await db.scalar(stmt.execution_options(populate_existing=True))
            if journal is None:
                raise
    return journal


async def _accounts_by_number(db: AsyncSession, company: Company) -> dict[str, Account]:
    accounts = await db.scalars(select(Account).where(Account.company_id == company.id))
    return {account.account_number: account for account in accounts}


async def _resolve_tax_code(db: AsyncSession, company: Company, code: str) -> TaxCode:
    if "\x00" in code:
        safe_code = code.replace("\x00", "")
        raise UnknownTaxCodeError(f"mva-koden {safe_code!r} finnes ikke for dette selskapet")
    tax_code = await db.scalar(
        select(TaxCode)
        .where(TaxCode.company_id == company.id, TaxCode.code == code)
        .options(selectinload(TaxCode.rates))
    )
    if tax_code is None:
        raise UnknownTaxCodeError(f"mva-koden {code!r} finnes ikke for dette selskapet")
    return tax_code


async def _next_voucher_number(db: AsyncSession, journal_id: int, year: int) -> str:
    """``2026-0001`` and upwards, per journal and year.

    Bilagsnummer must be sequential, so this counts from the highest numeric
    suffix in use for ``year``. Scanning matching ``YYYY-`` prefixes in Python
    avoids SQL string-MAX lexicographical lockouts at 10 000 (``"2026-9999" >
    "2026-10000"``) and prevents non-standard imported IDs from resetting the
    sequence back to ``0001``.
    """
    # Serialize concurrent postings into the same journal by locking the parent
    # Journal row before computing the next sequential voucher number (C2).
    # Scope strictly by (journal_id, transaction_id prefix), matching the
    # unique constraint ``uq_gl_transaction_journal_id``, so a voucher whose
    # financial_year differs from its transaction_id prefix can never cause a
    # duplicate-number collision.
    await db.execute(select(Journal.id).where(Journal.id == journal_id).with_for_update())
    prefix = f"{year}-"
    existing_ids = await db.scalars(
        select(Transaction.transaction_id).where(
            Transaction.journal_id == journal_id,
            Transaction.transaction_id.like(f"{prefix}%"),
        )
    )
    highest_num = 0
    for tx_id in existing_ids:
        suffix = str(tx_id)[len(prefix) :]
        if suffix.isascii() and suffix.isdigit():
            val = int(suffix)
            highest_num = max(highest_num, val)
    return f"{year}-{highest_num + 1:04d}"


def _require_account(accounts: dict[str, Account], number: str) -> Account:
    account = accounts.get(number)
    if account is None:
        raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
    return account


def _basis_account(
    accounts: dict[str, Account], catalogue_number: str, chosen: str | None
) -> Account:
    """The account the amount is booked to: the category's, or one like it.

    A person may book a category to another account of the **same type** in
    their own kontoplan: «Datakostnad» to a 6820 they added for hosting, a
    sale to a 3050 for one product line. The type is what keeps that choice
    from moving the amount between the balance sheet and the income statement,
    which is the one thing a category exists to get right. The accounts the
    code refers to by number are never a choice; a cost booked to 2710 is a
    deduction nobody claimed.

    A deactivated account is refused whichever way it was reached, with a
    message that says where it can be switched back on.
    """
    default = accounts.get(catalogue_number)
    if default is None:
        raise ChartIncompleteError(f"kontoplanen mangler konto {catalogue_number}")
    account = default
    cleaned_chosen = (chosen or "").strip() or None
    if cleaned_chosen is not None and cleaned_chosen != catalogue_number:
        picked = accounts.get(cleaned_chosen)
        if picked is None:
            safe_chosen = cleaned_chosen.replace("\x00", "")
            raise AccountNotFoundError(f"kontoplanen har ingen konto {safe_chosen}")
        if picked.account_number in kontoplan.LOCKED_ACCOUNTS:
            raise InvalidAccountNumberError(
                f"konto {cleaned_chosen} brukes av {brand_name()} selv og kan ikke velges for en "
                "betaling"
            )
        if picked.account_type is not default.account_type:
            raise InvalidAccountNumberError(
                f"konto {cleaned_chosen} er en {picked.account_type.value}skonto, og typen du "
                f"valgte føres på en {default.account_type.value}skonto"
            )
        account = picked
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {account.account_number} er deaktivert. Aktiver den i kontoplanen, eller "
            "velg en annen konto"
        )
    return account


def _check_gross(amount: Decimal) -> Decimal:
    if not isinstance(amount, Decimal):  # pragma: no cover - pydantic coerces first
        raise InvalidAmountError("beløpet må være et gyldig tall")
    if not amount.is_finite():
        raise InvalidAmountError("beløpet må være et gyldig tall")
    exponent = amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError("beløpet kan ikke ha brøkdeler av et øre")
    if abs(amount.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
        raise InvalidAmountError("beløpet er for stort")
    if amount <= ZERO:
        raise InvalidAmountError("beløpet må være større enn null")
    return amount


def is_vat_rounding_adjustment(gross: Decimal, vat_free: Decimal) -> bool:
    """Whether a non-zero ``vat_free`` split represents invoice øresavrunding (<= 1 kr)."""
    abs_free = abs(vat_free)
    return ZERO < abs_free <= Decimal("1.00") and abs_free < gross * Decimal("0.10")


def resolve_explicit_vat(
    gross: Decimal,
    rate: Decimal,
    *,
    tax_code: str,
    seed: SeedTaxCode | None,
    vat_amount: Decimal,
) -> tuple[Decimal, Decimal, Decimal]:
    """Validate an explicit VAT override and derive ``(taxable_net, vat, vat_free)``.

    For mixed-VAT bills (such as a mobile phone bill where only part of the
    total carries 25 % VAT), rounded Norwegian invoices (``øresavrunding``),
    or invoices carrying a VAT-free deduction (such as strømstøtte, a VAT-free
    credit, or a prior overpayment netted on the bill), the person enters the
    total gross amount paid, the VAT code (e.g. ``1``), and the exact VAT
    amount printed on the invoice. Keeping a mismatched
    ``tax_base * rate != tax_amount`` on one SAF-T line is wrong, so we derive:

    - a taxable line with exact ``taxable_net = vat / rate`` and ``vat``, plus
    - a signed VAT-free adjustment line (code ``0``) for
      ``vat_free = gross - (taxable_net + vat)``.

    Positive ``vat_free`` posts on the same side as the trade (VAT-free items
    or upward rounding); negative ``vat_free`` posts on the opposite side
    (VAT-free credits/deductions or downward rounding). Within 0-2 øre above
    ``split_gross`` we keep a single basis line. Always satisfies
    ``taxable_net + vat + vat_free == gross`` for domestic codes (and
    ``taxable_net == gross``, ``vat_free == 0`` for reverse-charge and
    vat-only codes).
    """
    gross = _check_gross(gross)
    if (
        not isinstance(rate, Decimal)
        or not rate.is_finite()
        or rate < ZERO
        or abs(rate.adjusted()) > posting.MAX_DECIMAL_EXPONENT
    ):
        raise InvalidAmountError("sats er for stort")
    if not isinstance(vat_amount, Decimal) or not vat_amount.is_finite():
        raise InvalidAmountError("mva-beløpet må være et gyldig desimaltall")
    exponent = vat_amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError("mva-beløpet kan ikke ha brøkdeler av et øre")
    if abs(vat_amount.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
        raise InvalidAmountError("beløpet er for stort")
    if vat_amount < ZERO:
        raise InvalidAmountError("mva-beløpet kan ikke være negativt")
    vat = posting.quantize_money(vat_amount)

    if seed is not None and seed.vat_only:
        if vat != gross:
            raise InvalidAmountError(
                f"for mva-kode {tax_code} er hele beløpet mva, så mva-beløpet må være lik "
                f"totalbeløpet ({gross:.2f} kr)"
            )
        return gross, gross, ZERO

    if seed is not None and seed.reverse_charge:
        expected = posting.compute_tax(gross, rate)
        # Foreign invoices print 0.00 Norwegian VAT on their face, so callers
        # passing vat_amount=0.00 alongside a reverse-charge code mean "no
        # override" (matching cashflow_import.py) and get the statutory amount.
        if vat not in (ZERO, expected):
            raise InvalidAmountError(
                f"mva-beløp kan ikke overstyres for omvendt avgiftsplikt "
                f"(kode {tax_code} gir alltid {expected:.2f} kr)"
            )
        return gross, expected, ZERO

    if rate == ZERO:
        if vat > ZERO:
            raise InvalidAmountError(
                f"mva-kode {tax_code} har 0 % sats og kan ikke ha mva-beløp større enn 0"
            )
        return gross, ZERO, ZERO

    if vat == ZERO:
        raise InvalidAmountError(
            f"mva-beløp 0,00 passer ikke med mva-kode {tax_code}. "
            "Velg mva-kode 0 hvis hele beløpet er uten mva"
        )

    _full_net, full_vat = posting.split_gross(gross, rate)
    if vat >= gross:
        raise InvalidAmountError(
            f"mva-beløpet ({vat:.2f} kr) må være lavere enn totalbeløpet ({gross:.2f} kr)"
        )
    # Within 0-2 øre above mathematical split_gross on a fully taxed bill, keep a
    # single basis line instead of creating a tiny rounding-credit composite line.
    if full_vat <= vat <= full_vat + Decimal("0.02"):
        return gross - vat, vat, ZERO

    raw_taxable_net = vat / rate
    if (
        not raw_taxable_net.is_finite()
        or abs(raw_taxable_net.adjusted()) > posting.MAX_DECIMAL_EXPONENT
    ):
        raise InvalidAmountError("beløpet er for stort")
    taxable_net = posting.quantize_money(raw_taxable_net)
    if taxable_net <= ZERO:
        return gross - vat, vat, ZERO
    if vat < full_vat and taxable_net + vat >= gross:
        return gross - vat, vat, ZERO
    vat_free = gross - (taxable_net + vat)
    return taxable_net, vat, vat_free


async def _accounts_for(
    db: AsyncSession,
    company: Company,
    wanted: Sequence[tuple[cashflow.CashFlowType, str | None]],
    *,
    payment_method: PaymentMethod = PaymentMethod.BANK,
) -> dict[str, Account]:
    """The kontoplan by number, with any add-on or on-demand account these entries need.

    A farm category books to a NIBIO account the add-on adds to the kontoplan.
    Books that have the add-on through their næringskode, and that nobody has
    switched on by hand, may not have the account yet; it is added here the
    first time a category needs it, from the same table the switch adds from,
    rather than refusing a farm's first milk settlement with a missing account.
    The same holds for the account a person moved the category to, when that is
    one of the add-on's (the levy moved from milk to slaughter), and for
    ``2385 Kredittkortgjeld`` on companies created before it joined the starter
    chart. Every other missing account stays the person's to create.
    """
    accounts = await _accounts_by_number(db, company)
    needs_credit_card = payment_method is PaymentMethod.KREDITTKORT or any(
        entry_type.account_number == CREDIT_CARD_ACCOUNT or chosen == CREDIT_CARD_ACCOUNT
        for entry_type, chosen in wanted
    )
    if needs_credit_card and CREDIT_CARD_ACCOUNT not in accounts:
        accounts[CREDIT_CARD_ACCOUNT] = await kontoplan.ensure_seeded_account(
            db, company=company, number=CREDIT_CARD_ACCOUNT
        )
    for on_demand_account in (
        EXEMPT_SALES_ACCOUNT,
        TAX_PAYABLE_ACCOUNT,
        ADVANCE_TAX_ACCOUNT,
        AGA_PAYABLE_ACCOUNT,
        DIVIDEND_PAYABLE_ACCOUNT,
        SALARY_PAYABLE_ACCOUNT,
        EMPLOYEE_GIFT_ACCOUNT,
        REPRESENTATION_DEDUCTIBLE_ACCOUNT,
        REPRESENTATION_NONDEDUCTIBLE_ACCOUNT,
        GIFT_DEDUCTIBLE_ACCOUNT,
        GIFT_NONDEDUCTIBLE_ACCOUNT,
    ):
        needs_account = any(
            entry_type.account_number == on_demand_account or chosen == on_demand_account
            for entry_type, chosen in wanted
        )
        if needs_account and on_demand_account not in accounts:
            accounts[on_demand_account] = await kontoplan.ensure_seeded_account(
                db, company=company, number=on_demand_account
            )
    farm_enabled = landbruk.is_enabled(company)
    for entry_type, chosen in wanted:
        if entry_type.segment is None and not farm_enabled:
            continue
        for number in (entry_type.account_number, chosen):
            if number is None or number in accounts or number not in LANDBRUK_ACCOUNTS_BY_NUMBER:
                continue
            accounts[number] = await kontoplan.ensure_seeded_account(
                db, company=company, number=number
            )
    return accounts


@dataclass(frozen=True)
class _Trade:
    """The lines one category produces, and the money it moved.

    ``lines`` are the basis line and its VAT lines, in posting order and without
    record ids, which the voucher assigns once every trade is in. ``cash`` is
    signed: what this trade adds to the payment account (positive) or takes
    from it. ``split_vat`` is True when an explicit partial VAT override split
    one payment into a taxable basis line and a VAT-free remainder line.
    """

    lines: list[TransactionLine]
    cash: Decimal
    split_vat: bool = False


async def _unallocated_subledger_balance(
    db: AsyncSession,
    *,
    company_id: int,
    account_id: int,
    account_number: str,
) -> Decimal:
    """Open unallocated (``party_id IS NULL``) balance on 1500 (Dr-Cr) or 2400 (Cr-Dr)."""
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company_id,
                Transaction.posted_at.is_not(None),
                TransactionLine.account_id == account_id,
                TransactionLine.party_id.is_(None),
            )
        )
    ).one()
    debit = Decimal(str(row[0]))
    credit = Decimal(str(row[1]))
    if account_number == RECEIVABLES_ACCOUNT:
        return posting.quantize_money(debit - credit)
    return posting.quantize_money(credit - debit)


async def _trade(
    db: AsyncSession,
    *,
    company: Company,
    entry_type: cashflow.CashFlowType,
    occurred_on: date,
    gross: Decimal,
    description: str,
    tax_code: str | None,
    account_number: str | None,
    party: Party | None,
    accounts: dict[str, Account],
    vat_amount: Decimal | None = None,
    unallocated_consumed: dict[str, Decimal] | None = None,
) -> _Trade:
    """The basis and VAT lines for one category, as both kinds of entry book them.

    An ordinary entry is one of these and the payment line; a composite entry is
    several and one payment line for what they net to. Written once, so a
    settlement's milk line and a milk payment of its own cannot come to disagree
    about the rate, the deduction or which side the VAT goes on.
    """
    # Registration is read on the entry's own date, not today's: a purchase
    # made before the registration took effect carried no deduction, whenever
    # it is typed in. See .vatstatus for what an unregistered business gets.
    registered = vatstatus.registered_on(company, occurred_on)
    if not registered and entry_type.code in vatstatus.REGISTERED_ONLY_TYPES:
        raise TaxCodeNotAllowedError(
            f"selskapet var ikke mva-registrert {occurred_on.isoformat()}, og da er mva betalt "
            "ved innførsel en del av det varene kostet. Før hele regningen som varekjøp"
        )
    code = (
        tax_code
        if tax_code is not None
        else vatstatus.default_tax_code(entry_type.default_tax_code, registered)
    )
    allowed = vatstatus.allowed_tax_codes_on(company, occurred_on)
    if allowed is not None and code not in allowed:
        reason = vatstatus.code_refusal_reason(company, code, occurred_on)
        suffix = (
            "" if code == vatstatus.OUTSIDE_VAT_ACT_CODE else ". Bruk kode 0, så føres hele beløpet"
        )
        raise TaxCodeNotAllowedError(f"{reason}{suffix}")
    if cashflow.is_subledger_settlement(entry_type):
        cleaned_chosen = (account_number or "").strip() or None
        if cleaned_chosen is not None and cleaned_chosen != entry_type.account_number:
            raise InvalidAccountNumberError(
                f"«{entry_type.label}» føres alltid på konto {entry_type.account_number}"
            )
        if code != NO_VAT_CODE:
            raise TaxCodeNotAllowedError(
                "oppgjør mot kundefordringer (1500) eller leverandørgjeld (2400) føres alltid "
                "uten mva (kode 0), fordi mva allerede er ført på fakturaen"
            )
    elif entry_type.account_number == INPUT_VAT_ACCOUNT:
        cleaned_chosen = (account_number or "").strip() or None
        if cleaned_chosen is not None and cleaned_chosen != entry_type.account_number:
            raise InvalidAccountNumberError(
                f"«{entry_type.label}» føres alltid på konto {entry_type.account_number}"
            )
    basis_account = _basis_account(accounts, entry_type.account_number, account_number)
    if cashflow.is_subledger_settlement(entry_type):
        if party is None:
            unallocated = await _unallocated_subledger_balance(
                db,
                company_id=company.id,
                account_id=basis_account.id,
                account_number=basis_account.account_number,
            )
            consumed = (
                unallocated_consumed.get(basis_account.account_number, ZERO)
                if unallocated_consumed is not None
                else ZERO
            )
            if unallocated - consumed < gross:
                if basis_account.account_number == RECEIVABLES_ACCOUNT:
                    raise InvalidAccountNumberError(
                        "konto 1500 (Kundefordringer) krever at du velger kunde, eller "
                        "avstemmer banklinjen mot en åpen kundefaktura"
                    )
                raise InvalidAccountNumberError(
                    "konto 2400 (Leverandørgjeld) krever at du velger leverandør, eller "
                    "avstemmer banklinjen mot en åpen leverandørfaktura"
                )
            if unallocated_consumed is not None:
                unallocated_consumed[basis_account.account_number] = consumed + gross
        elif party.balance_account_id != basis_account.id:
            if basis_account.account_number == RECEIVABLES_ACCOUNT:
                raise InvalidAccountNumberError(
                    f"{party.name} er ikke en kunde på konto {RECEIVABLES_ACCOUNT}. "
                    "Velg en kunde for å gjøre opp en kundefordring"
                )
            raise InvalidAccountNumberError(
                f"{party.name} er ikke en leverandør på konto {PAYABLES_ACCOUNT}. "
                "Velg en leverandør for å gjøre opp leverandørgjeld"
            )
    tax = await _resolve_tax_code(db, company, code)
    rate = posting.rate_on(tax, occurred_on)
    seed = TAX_CODES_BY_CODE.get(code) or TAX_CODES_BY_CODE.get(tax.standard_tax_code)
    reverse_charge = seed is not None and seed.reverse_charge
    vat_only = seed is not None and seed.vat_only
    if entry_type.account_number == INPUT_VAT_ACCOUNT and not vat_only:
        raise TaxCodeNotAllowedError(
            "mva betalt ved innførsel (tollpass) føres alltid med mva-kode 14 (25 %) "
            "eller 15 (15 %)"
        )
    # Match VAT-code side to the trade's side (books_as): otherwise GL posts
    # onto 2700/2710 using books_as while MVA-melding aggregates by CodeKind,
    # permanently breaking 2700/2710 reconciliation and inverting reverse charge.
    code_kind = kind_of(tax.standard_tax_code) or kind_of(code)
    if code_kind is not None:
        if entry_type.books_as is CashFlowDirection.INN and code_kind is not CodeKind.UTGAAENDE:
            raise TaxCodeNotAllowedError(
                f"mva-kode {code} gjelder kjøp, ikke salg (bruk f.eks. 3, 31, 33, 6 eller 0)"
            )
        if entry_type.books_as is CashFlowDirection.UT and code_kind is CodeKind.UTGAAENDE:
            raise TaxCodeNotAllowedError(
                f"mva-kode {code} gjelder salg, ikke kjøp (bruk f.eks. 1, 11, 13 eller 0)"
            )
    vat_free = ZERO
    if vat_amount is not None:
        net, vat, vat_free = resolve_explicit_vat(
            gross,
            rate,
            tax_code=code,
            seed=seed,
            vat_amount=vat_amount,
        )
    elif vat_only:
        # Codes 14 and 15: the bill is the tax and nothing else. The basis it
        # was calculated on is the customs value of goods paid for elsewhere,
        # so it is derived back from the amount rather than asked for: SAF-T
        # wants a basis on every taxed line, and the MVA-melding reports only
        # the deduction for these codes, so an øre of rounding in the derived
        # basis reaches nobody.
        net = gross
        vat = gross
    elif reverse_charge:
        # Innførsel and services bought abroad: the foreign seller charged no
        # Norwegian VAT, so nothing is carved out of what was paid. The whole
        # amount is the cost, and the VAT is computed on top of it as an amount
        # the buyer owes and, when deductible, reclaims in the same breath.
        net = gross
        vat = posting.compute_tax(gross, rate)
    else:
        net, vat = posting.split_gross(gross, rate)
        if net == ZERO:
            # Only reachable with an absurd rate, but a zero-amount line does
            # not post at all; booking the whole amount as basis is the safe
            # reading.
            net, vat = gross, ZERO

    clean_description = description.replace("\x00", "").strip()[:255]
    is_incoming = entry_type.direction is CashFlowDirection.INN
    basis_line = TransactionLine(
        # Whatever the category says, a vat-only code lands on 2710: picking 14
        # under "Varekjøp" means the bill was the border VAT, and booking it to
        # 4000 would make a deductible tax a cost.
        account=_require_account(accounts, INPUT_VAT_ACCOUNT) if vat_only else basis_account,
        # On the basis line, like the tax information: SAF-T puts
        # CustomerID/SupplierID on the line describing the trade, not on the
        # one describing the money movement.
        party=party,
        description=clean_description,
        debit=ZERO if is_incoming else net,
        credit=net if is_incoming else ZERO,
        # What this line was booked as, so a composite entry reads back line
        # by line (see TransactionLine.entry_type).
        entry_type=entry_type.code,
    )
    # On the basis line, never on the VAT line (see posting.set_tax_information).
    # The one exception is a vat-only code, where the two are the same line.
    if vat_only and rate > ZERO:
        raw_basis = gross / rate
        if not raw_basis.is_finite() or abs(raw_basis.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
            raise InvalidAmountError("beløpet er for stort")
        basis = posting.quantize_money(raw_basis)
    else:
        basis = net
    posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=basis, amount=vat)
    lines = [basis_line]

    if vat_only:
        pass
    elif vat > ZERO and reverse_charge:
        # Both sides, because the buyer is both parties to this VAT. 2700 is
        # what is owed on the import; 2710 is the deduction, present only when
        # the purchase carries the right to one. Deductible, they cancel and the
        # entry costs nothing extra, but both still have to be posted, because
        # the MVA-melding reports the amount twice and a single net-zero line
        # would report it nowhere.
        #
        # On a refund both sides go back the other way. The import was undone,
        # so the calculated VAT is no longer owed and the deduction taken
        # against it is no longer due.
        #
        # A refund *of an import*, which is the money-in half of the reversals.
        # A kreditnota is a reversal too and goes the other way, and reverse
        # charge is a purchase-side treatment, so it must not reach this flip.
        undone = entry_type.is_refund and is_incoming
        lines.append(
            TransactionLine(
                account=_require_account(accounts, OUTPUT_VAT_ACCOUNT),
                description=f"Beregnet mva ved innførsel, kode {code}",
                debit=vat if undone else ZERO,
                credit=ZERO if undone else vat,
            )
        )
        if seed is not None and seed.deductible:
            lines.append(
                TransactionLine(
                    account=_require_account(accounts, INPUT_VAT_ACCOUNT),
                    description=f"Fradrag innførselsmva, kode {code}",
                    debit=ZERO if undone else vat,
                    credit=vat if undone else ZERO,
                )
            )
        else:
            # Not deductible, so the amount is a real cost rather than a wash.
            # It belongs on the same account as the purchase it arose from, and
            # on a refund it leaves that account again with the purchase.
            lines.append(
                TransactionLine(
                    account=basis_account,
                    description=f"Ikke fradragsberettiget innførselsmva, kode {code}",
                    debit=ZERO if undone else vat,
                    credit=vat if undone else ZERO,
                )
            )
    elif vat > ZERO:
        # Which side of the VAT accounts this belongs to is the trade's
        # direction, not the bank's, and on the two reversal families those
        # differ. A refund is money in on a purchase: its VAT is the deduction
        # going back the way it came, so credited to 2710 it reduces the input
        # VAT for the period, while credited to 2700 it would report tax owed on
        # a sale that never happened: for the eBay refund, 5 253 kroner of tax
        # on a cancelled purchase. A kreditnota is money out on a sale, and it
        # is the same mistake in the other direction: debited to 2710 it claims
        # a deduction on goods the company sold, when what it should do is give
        # back the output VAT it charged the customer, on 2700.
        #
        # ``books_as`` is that distinction, stated once in the catalogue.
        owed_on_a_sale = entry_type.books_as is CashFlowDirection.INN
        lines.append(
            TransactionLine(
                account=_require_account(
                    accounts, OUTPUT_VAT_ACCOUNT if owed_on_a_sale else INPUT_VAT_ACCOUNT
                ),
                description=f"Mva {code}",
                debit=ZERO if is_incoming else vat,
                credit=vat if is_incoming else ZERO,
            )
        )
    if vat_free != ZERO:
        no_vat_tax = await _resolve_tax_code(db, company, NO_VAT_CODE)
        abs_free = abs(vat_free)
        # Positive vat_free adds a VAT-free part on the same side as the trade
        # (mixed-VAT bill or upward øresavrunding). Negative vat_free posts a
        # VAT-free deduction/credit on the opposite side (VAT-free rebate,
        # strømstøtte, prior overpayment netted on the bill, or downward
        # øresavrunding) so the taxable line preserves exact SAF-T tax_base * rate.
        free_on_credit = is_incoming if vat_free > ZERO else not is_incoming
        if is_vat_rounding_adjustment(gross, vat_free):
            free_suffix = "(øresavrunding)"
        elif vat_free > ZERO:
            free_suffix = "(del uten mva)"
        else:
            free_suffix = "(fradrag uten mva)"
        no_vat_line = TransactionLine(
            account=basis_account,
            party=party,
            description=f"{clean_description} {free_suffix}"[:255],
            debit=ZERO if free_on_credit else abs_free,
            credit=abs_free if free_on_credit else ZERO,
            entry_type=entry_type.code,
        )
        posting.set_tax_information(
            no_vat_line, tax_code=no_vat_tax, rate=ZERO, basis=abs_free, amount=ZERO
        )
        lines.append(no_vat_line)
    return _Trade(lines=lines, cash=gross if is_incoming else -gross, split_vat=vat_free != ZERO)


def _numbered(lines: list[TransactionLine]) -> list[TransactionLine]:
    """Give each line its SAF-T RecordID, from one, in posting order."""
    for index, line in enumerate(lines, start=1):
        line.record_id = str(index)
    return lines


def _allocate(trade: _Trade, values: Sequence[DimensionValue]) -> None:
    """Put the avdeling, prosjekt or driftsgren the person chose on the trade's own lines.

    The basis line, and any further line on the same account: the
    non-deductible VAT on an import is part of what the purchase cost the
    driftsgren. Not the VAT lines and not the bank line, which are balance-sheet
    movements no result per avdeling reads.
    """
    if not values:
        return
    basis = trade.lines[0]
    for line in trade.lines:
        if line is basis or line.account is basis.account:
            dimensions.allocate(line, values)


async def get_voucher(db: AsyncSession, *, company: Company, voucher_pk: int) -> Transaction:
    """One voucher belonging to ``company``, with its lines and accounts loaded."""
    if voucher_pk < 1 or voucher_pk > _MAX_PG_INT32:
        raise VoucherNotFoundError("finner ikke bilaget")
    transaction = await db.scalar(
        _voucher_query().where(Transaction.id == voucher_pk, Journal.company_id == company.id)
    )
    if transaction is None:
        raise VoucherNotFoundError("finner ikke bilaget")
    return transaction


def _voucher_query() -> Select[tuple[Transaction]]:
    return (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .options(
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
            # With the values, so a reversal's copy of an allocation knows its
            # dimension (posting._dimension_of) without a lazy load.
            selectinload(Transaction.lines)
            .selectinload(TransactionLine.analysis)
            .selectinload(TransactionLineAnalysis.dimension_value),
        )
    )
