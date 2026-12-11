"""Uttak, tap på krav, justering and tilbakeføring: VAT with a spesifikasjon.

Four events that change what a company owes in VAT without money moving through
the bank, and which the MVA-melding reports on lines of their own, marked with
a ``spesifikasjon``. Until this module the ledger had nowhere to record them, so
a business that wrote off a customer's invoice either left the VAT it had
already paid on that sale unclaimed, or booked it as an ordinary deduction and
told Skatteetaten something different from what happened.

Each is an ordinary posted voucher in a journal of its own (``MVAJ``), and the
line carrying the tax information also carries ``vat_specification``. That is
all the melding needs: :func:`myntos.domain.mva.melding.aggregate` groups on it.
Reversal is the ledger's ordinary reversal, which copies the specification, so
an undone tap på krav cancels inside its own melding line.

The shapes, each matching Skatteetaten's ``eksempelMedAlleTilfeller.xml``:

**Uttak** (merverdiavgiftsloven kapittel 3, «uttak»). Goods or services taken out
of the business, for the owner or for a purpose outside the VAT area, are taxed
as though sold at their ordinary value. Entered as that value (the basis)::

    2060 Privatkonto        D  1 250    ← or another account the person names
    3000 Salgsinntekt       K  1 000    ← kode 3, spesifikasjon uttak
    2700 Utgående mva       K    250

Reported as a sale: grunnlag, sats, positive merverdiavgift. Credited to the
sales account because the næringsspesifikasjon's post is «Salg og uttak med
mva-plikt»; uttak is turnover there, not a reduction of cost.

**Tap på krav** (§ 4-7). The VAT charged on a sale the customer never paid may
be taken back once the loss is final. Entered as the claim written off, VAT
included, since that is the figure on the customer's account::

    7830 Tap på fordringer  D  1 000    ← kode 1, spesifikasjon tapPåKrav
    2710 Inngående mva      D    250
    1500 Kundefordringer    K  1 250    ← the customer, when named

Reported as a deduction: merverdiavgift alone, negative. Code 1, 11, 12 or 13
by the rate the sale carried. On 2710 because the melding reports it among the
deductions, and the period's settlement then moves it like any other.

**Justering** (kapittel 9). The yearly adjustment of the deduction on a capital
good whose use has changed. Entered as the VAT amount, signed as the melding
signs it: positive is owed back, negative is a further deduction.

**Tilbakeføring** (also kapittel 9). A passenger car or a building whose deduction must
be repaid in full. Entered as the VAT amount, always owed.

For both of the last two the amount *is* the tax, as on a tollpass (codes 14
and 15), and there is no basis in the voucher. The tax information sits on the
other line, the account the effect lands on, with its tax side set by the
direction of the VAT rather than of the line: a tilbakeføring debits a cost and
credits 2710, and the VAT on it is owed, which is SAF-T's ``CreditTaxAmount``.
That is why :func:`~myntos.domain.ledger.posting.set_tax_information`, which
puts the tax on the line's own side, is not used for them. The basis written is
the amount divided by the rate, the same derivation the tollpass uses, because
SAF-T wants one and the melding reports none.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import kontoplan, parties, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    KNOWN_ACCOUNTS,
    OTHER_SHORT_TERM_DEBT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import AlreadyReversedError, InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.vatstatus import OUTSIDE_VAT_ACT_CODE, registered_on
from myntos.domain.mva.codes import (
    MVA_CODES,
    SPESIFIKASJON_CODES,
    CodeKind,
    Meldingskategori,
    Spesifikasjon,
)
from myntos.domain.mva.errors import (
    AdjustmentNotFoundError,
    InvalidAdjustmentError,
    NotVatRegisteredError,
)
from myntos.domain.mva.periods import PeriodType, UnknownPeriodError, parse_period_type, termin_for

ADJUSTMENT_JOURNAL_ID = "MVAJ"
ADJUSTMENT_JOURNAL_DESCRIPTION = "Uttak, tap på krav og justering av mva"
ADJUSTMENT_JOURNAL_TYPE = "mva"

#: Voucher types for termin transfers (moving VAT reporting between termins,
#: e.g. for etterfakturert MVA) and pre-registration code-6 reclassifications.
TERMINFLYTTING_VOUCHER_TYPE = "mva_terminflytting"
KODE6_RECLASS_VOUCHER_TYPE = "mva_kode6_ompostering"

#: Default basis account for each VAT code supported by termin-flytting.
#: Covers every ordinary output and input VAT code in the MVA-melding.
TERMINFLYTTING_DEFAULT_ACCOUNTS: dict[str, str] = {
    "3": "3000",
    "31": "3010",
    "33": "3020",
    "32": "3000",
    "5": "3100",
    "6": "3100",
    "51": "3100",
    "52": "3120",
    "1": "4000",
    "11": "4000",
    "13": "4000",
    "12": "4000",
}

_BLOCKED_RECLASS_ACCOUNTS: frozenset[str] = frozenset(
    {
        INPUT_VAT_ACCOUNT,
        OUTPUT_VAT_ACCOUNT,
        IMPORT_INPUT_VAT_ACCOUNT,
        VAT_SETTLEMENT_ACCOUNT,
        RECEIVABLES_ACCOUNT,
        PAYABLES_ACCOUNT,
        OTHER_SHORT_TERM_DEBT_ACCOUNT,
    }
)

_PAIR_PREFIX = "mvaflytt:"

#: The sales account an uttak is credited to, by code. The same accounts the
#: cash-flow catalogue sells on at each rate.
UTTAK_INCOME_ACCOUNTS: dict[str, str] = {"3": "3000", "31": "3010", "33": "3020"}

#: Where the other side goes unless the person names an account.
DEFAULT_ACCOUNTS: dict[Spesifikasjon, str] = {
    # The owner's private use is the ordinary uttak; a gift to a customer is
    # the other one, and the person names that cost account themselves.
    Spesifikasjon.UTTAK: "2060",
    Spesifikasjon.TAP_PAA_KRAV: "7830",
    # A cost when owed back, a reduction of cost when deducted. Neither has an
    # account of its own in NS 4102, and 7790 is the one the starter chart has.
    Spesifikasjon.JUSTERING: "7790",
    Spesifikasjon.TILBAKEFOERING: "7790",
}

ZERO = Decimal("0.00")


def voucher_type(spesifikasjon: Spesifikasjon) -> str:
    return f"mva_{spesifikasjon.value}"


async def _journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == ADJUSTMENT_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=ADJUSTMENT_JOURNAL_ID,
            description=ADJUSTMENT_JOURNAL_DESCRIPTION,
            journal_type=ADJUSTMENT_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


def _check_amount(amount: Decimal, *, signed: bool) -> Decimal:
    exponent = amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAdjustmentError("beløpet kan ikke ha brøkdeler av et øre")
    if amount == ZERO or (amount < ZERO and not signed):
        raise InvalidAdjustmentError("beløpet må være større enn null")
    return amount


def _other_account(
    accounts: dict[str, Account], spesifikasjon: Spesifikasjon, chosen: str | None
) -> Account:
    number = chosen or DEFAULT_ACCOUNTS[spesifikasjon]
    account = accounts.get(number)
    if account is None:
        raise InvalidAdjustmentError(f"kontoplanen har ingen konto {number}")
    if number in {INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT, RECEIVABLES_ACCOUNT}:
        # Each of these is already a line of its own in the voucher; naming one
        # as the other side would post a VAT amount against itself.
        raise InvalidAdjustmentError(f"konto {number} kan ikke være motkonto her")
    if spesifikasjon is Spesifikasjon.TAP_PAA_KRAV and account.account_type is not (
        AccountType.KOSTNAD
    ):
        raise InvalidAdjustmentError("tap på krav føres på en kostnadskonto, som 7830")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {number} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
        )
    return account


def _line(
    record_id: str, account: Account, amount: Decimal, *, debit: bool, text: str
) -> TransactionLine:
    return TransactionLine(
        record_id=record_id,
        account=account,
        description=text,
        debit=amount if debit else ZERO,
        credit=ZERO if debit else amount,
    )


async def record_adjustment(
    db: AsyncSession,
    *,
    company: Company,
    spesifikasjon: Spesifikasjon,
    occurred_on: date,
    tax_code: str,
    amount: Decimal,
    description: str,
    account_number: str | None = None,
    party_pk: int | None = None,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Post one uttak, tap på krav, justering or tilbakeføring.

    ``amount`` means what the module docstring says per kind: the basis for an
    uttak, the claim written off (VAT included) for a tap på krav, and the VAT
    itself, signed as the melding signs it, for the other two.

    Refused for a company that was not registered on the date: these are
    melding lines and nothing else, and an unregistered company files no
    melding to put them in.
    """
    if spesifikasjon not in SPESIFIKASJON_CODES:
        raise InvalidAdjustmentError(f"Myntos fører ikke «{spesifikasjon.value}» ennå")
    if tax_code not in SPESIFIKASJON_CODES[spesifikasjon]:
        allowed = ", ".join(sorted(SPESIFIKASJON_CODES[spesifikasjon], key=int))
        raise InvalidAdjustmentError(
            f"«{spesifikasjon.value}» rapporteres med mva-kode {allowed}, ikke {tax_code}"
        )
    if not registered_on(company, occurred_on):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {occurred_on.isoformat()}, og da finnes det "
            "ingen mva-melding å føre dette i"
        )
    signed = spesifikasjon is Spesifikasjon.JUSTERING
    figure = _check_amount(amount, signed=signed)
    text = description.strip() or spesifikasjon.value

    financial_year = await ledger_service.ensure_financial_year(
        db, company, occurred_on.year, on=occurred_on
    )
    if spesifikasjon is Spesifikasjon.TAP_PAA_KRAV and account_number is None:
        # A company set up before 7830 joined the starter chart gets it now,
        # from the seed, rather than a refusal about an account it never chose
        # to leave out.
        await kontoplan.ensure_seeded_account(db, company=company, number="7830")
    accounts = await ledger_service._accounts_by_number(db, company)
    other = _other_account(accounts, spesifikasjon, account_number)
    tax = await ledger_service._resolve_tax_code(db, company, tax_code)
    rate = posting.rate_on(tax, occurred_on)
    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )

    lines: list[TransactionLine] = []
    if spesifikasjon is Spesifikasjon.UTTAK:
        vat = posting.compute_tax(figure, rate)
        income = accounts[UTTAK_INCOME_ACCOUNTS[tax_code]]
        basis_line = _line("2", income, figure, debit=False, text=text)
        posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=figure, amount=vat)
        basis_line.vat_specification = spesifikasjon.value
        lines = [
            _line("1", other, figure + vat, debit=True, text=text),
            basis_line,
            _line("3", accounts[OUTPUT_VAT_ACCOUNT], vat, debit=False, text=text),
        ]
    elif spesifikasjon is Spesifikasjon.TAP_PAA_KRAV:
        net, vat = posting.split_gross(figure, rate)
        if vat == ZERO:
            raise InvalidAdjustmentError("beløpet er for lite til å inneholde mva")
        basis_line = _line("1", other, net, debit=True, text=text)
        posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=net, amount=vat)
        basis_line.vat_specification = spesifikasjon.value
        receivable = _line("3", accounts[RECEIVABLES_ACCOUNT], figure, debit=False, text=text)
        # On the receivable, because that is the customer's balance going down;
        # a written-off claim that left the customer's sub-ledger untouched would
        # still show them owing it in the SAF-T file.
        receivable.party = party
        lines = [
            basis_line,
            _line("2", accounts[INPUT_VAT_ACCOUNT], vat, debit=True, text=text),
            receivable,
        ]
    else:
        owed = figure > ZERO
        vat = abs(figure)
        # Owed back: a cost, and 2710 goes down. Deducted: the reverse.
        effect = _line("1", other, vat, debit=owed, text=text)
        effect.tax_code = tax
        effect.tax_rate = rate
        effect.tax_base = posting.quantize_money(vat / rate) if rate > ZERO else vat
        effect.debit_tax_amount = ZERO if owed else vat
        effect.credit_tax_amount = vat if owed else ZERO
        effect.vat_specification = spesifikasjon.value
        lines = [effect, _line("2", accounts[INPUT_VAT_ACCOUNT], vat, debit=not owed, text=text)]

    journal = await _journal(db, company)
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=text,
        voucher_type=voucher_type(spesifikasjon),
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


# --- Reading back ---------------------------------------------------------------


@dataclass(frozen=True)
class AdjustmentView:
    id: int
    voucher_no: str
    occurred_on: date
    spesifikasjon: str
    tax_code: str
    # As the melding will report it: positive owed, negative to the company's
    # credit. The grunnlag only for an uttak, which is the one reported with one.
    merverdiavgift: Decimal
    grunnlag: Decimal | None
    account_number: str
    account_description: str
    description: str
    is_reversal: bool
    reversed_by_id: int | None


def describe(transaction: Transaction, reversed_by_id: int | None) -> AdjustmentView | None:
    line = next((ln for ln in transaction.lines if ln.vat_specification is not None), None)
    if line is None or line.tax_code is None:
        return None
    vat = (line.credit_tax_amount or ZERO) - (line.debit_tax_amount or ZERO)
    uttak = line.vat_specification == Spesifikasjon.UTTAK.value
    grunnlag = None
    if uttak:
        base = line.tax_base or ZERO
        grunnlag = -base if (line.debit or ZERO) > ZERO else base
    other = next(
        (
            ln
            for ln in transaction.lines
            if ln is not line
            and ln.account.account_number
            not in {INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT, RECEIVABLES_ACCOUNT}
        ),
        line,
    )
    shown = other if uttak else line
    return AdjustmentView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        spesifikasjon=line.vat_specification or "",
        tax_code=line.tax_code.code,
        merverdiavgift=vat,
        grunnlag=grunnlag,
        account_number=shown.account.account_number,
        account_description=shown.account.description,
        description=transaction.description,
        is_reversal=transaction.reverses_transaction_pk is not None,
        reversed_by_id=reversed_by_id,
    )


async def list_adjustments(
    db: AsyncSession, *, company: Company, financial_year: int
) -> list[AdjustmentView]:
    transactions = list(
        await db.scalars(
            ledger_service._voucher_query()
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.financial_year == financial_year,
            )
            .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
        )
    )
    reversals = await ledger_service._reversal_map(db, [t.id for t in transactions])
    views = [describe(t, reversals.get(t.id)) for t in transactions]
    return [view for view in views if view is not None]


async def reverse_adjustment(
    db: AsyncSession, *, company: Company, voucher_pk: int, created_by_user_id: int | None
) -> Transaction:
    """Undo one, by the ledger's ordinary reversal, and only one of these.

    The journal and voucher type are part of the lookup so this route cannot be
    used to reverse a payment, an invoice, or one half of a paired termin
    transfer (which has its own route that reverses both vouchers together).
    """
    spes_types = {voucher_type(kind) for kind in SPESIFIKASJON_CODES}
    found = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Transaction.id == voucher_pk,
            Journal.company_id == company.id,
            Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
            Transaction.voucher_type.in_(spes_types),
        )
    )
    if found is None:
        raise AdjustmentNotFoundError("finner ikke mva-føringen")
    return await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=voucher_pk,
        created_by_user_id=created_by_user_id,
        allow_mvaj=True,
    )


# --- Pre-registration code-6 reclassification & termin transfers ------------------


def _period_type(company: Company) -> PeriodType:
    raw = company.vat_period_type or PeriodType.TO_MAANEDER.value
    try:
        return parse_period_type(raw)
    except UnknownPeriodError:
        return PeriodType.TO_MAANEDER


async def _resolve_reclass_account(
    db: AsyncSession,
    company: Company,
    *,
    chosen: str | None,
    default_number: str,
    require_income: bool = False,
) -> Account:
    number = (chosen or "").strip() or default_number
    if number in _BLOCKED_RECLASS_ACCOUNTS:
        raise InvalidAdjustmentError(f"konto {number} kan ikke brukes som grunnlagskonto her")
    accounts = await ledger_service._accounts_by_number(db, company)
    account = accounts.get(number)
    if account is None and chosen is None and number in KNOWN_ACCOUNTS:
        account = await kontoplan.ensure_seeded_account(db, company=company, number=number)
    if account is None:
        raise InvalidAdjustmentError(f"kontoplanen har ingen konto {number}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {number} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
        )
    if require_income and account.account_type is not AccountType.INNTEKT:
        raise InvalidAdjustmentError(
            f"konto {number} er ikke en inntektskonto; velg en salgskonto som 3100"
        )
    return account


async def record_code6_reclassification(
    db: AsyncSession,
    *,
    company: Company,
    occurred_on: date,
    amount: Decimal,
    description: str,
    account_number: str | None = None,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Report already-booked uncoded turnover under MVA-kode 6 without double-counting sales.

    Posts ``D <income_account> amount`` (no VAT code) and ``K <income_account> amount``
    with SAF-T code 6 (0 %, outside the VAT act) in journal ``MVAJ``. Net effect
    on the revenue account and on 2700/2710 is 0.00 kr, while the MVA-melding
    for ``occurred_on``'s termin includes the basis under code 6.
    """
    if company.vat_category == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value:
        raise InvalidAdjustmentError(
            "mva-kode 6 kan ikke rapporteres i en melding for omvendt avgiftsplikt"
        )
    allowed = vatstatus.allowed_tax_codes_on(company, occurred_on)
    if allowed is not None and OUTSIDE_VAT_ACT_CODE not in allowed:
        raise NotVatRegisteredError(
            vatstatus.code_refusal_reason(company, OUTSIDE_VAT_ACT_CODE, occurred_on)
        )
    figure = _check_amount(amount, signed=False)
    text = description.strip() or "Omsetning før mva-registrering (mva-kode 6)"

    financial_year = await ledger_service.ensure_financial_year(
        db, company, occurred_on.year, on=occurred_on
    )
    income = await _resolve_reclass_account(
        db, company, chosen=account_number, default_number="3100", require_income=True
    )
    tax = await ledger_service._resolve_tax_code(db, company, OUTSIDE_VAT_ACT_CODE)
    rate = posting.rate_on(tax, occurred_on)

    credit_line = _line("2", income, figure, debit=False, text=text)
    posting.set_tax_information(credit_line, tax_code=tax, rate=rate, basis=figure, amount=ZERO)
    lines = [
        _line("1", income, figure, debit=True, text=text),
        credit_line,
    ]
    journal = await _journal(db, company)
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=text[:255],
        voucher_type=KODE6_RECLASS_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    return transaction


async def reverse_code6_reclassification(
    db: AsyncSession, *, company: Company, voucher_pk: int, created_by_user_id: int | None
) -> Transaction:
    found = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Transaction.id == voucher_pk,
            Journal.company_id == company.id,
            Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
            Transaction.voucher_type == KODE6_RECLASS_VOUCHER_TYPE,
        )
    )
    if found is None:
        raise AdjustmentNotFoundError("finner ikke mva-omposteringen")
    return await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=voucher_pk,
        created_by_user_id=created_by_user_id,
        allow_mvaj=True,
    )


async def record_term_transfer(
    db: AsyncSession,
    *,
    company: Company,
    from_date: date,
    to_date: date,
    tax_code: str,
    basis: Decimal,
    description: str,
    account_number: str | None = None,
    created_by_user_id: int | None = None,
) -> tuple[Transaction, Transaction]:
    """Move reported VAT (basis and VAT amount) from one termin to another.

    Posts two immutable, balanced, linked vouchers in journal ``MVAJ`` (one on
    ``from_date`` reducing the source termin, one on ``to_date`` adding to the
    target termin). The basis account nets to 0.00 kr in both termins so
    revenue/cost is never double-counted, 2700/2710 moves cleanly so both
    termins reconcile with their MVA-melding to the exact øre, and 2990 Annen
    kortsiktig gjeld holds the temporary timing bridge when VAT > 0 and nets to
    0.00 kr across the pair.
    """
    code = tax_code.strip()
    if code not in TERMINFLYTTING_DEFAULT_ACCOUNTS:
        allowed_codes = ", ".join(TERMINFLYTTING_DEFAULT_ACCOUNTS)
        raise InvalidAdjustmentError(
            f"terminflytting støtter mva-kodene {allowed_codes}, ikke {code!r}"
        )
    if company.vat_category == Meldingskategori.OMVENDT_AVGIFTSPLIKT.value:
        raise InvalidAdjustmentError(
            "terminflytting gjelder alminnelig og primærnærings-mva-melding, "
            "ikke omvendt avgiftsplikt"
        )
    period_type = _period_type(company)
    from_termin = termin_for(period_type, from_date)
    to_termin = termin_for(period_type, to_date)
    if from_termin == to_termin:
        raise InvalidAdjustmentError(
            f"fra-dato ({from_date.isoformat()}) og til-dato ({to_date.isoformat()}) "
            f"ligger i samme mva-termin ({from_termin.label}). Velg datoer i to ulike terminer"
        )
    for day in (from_date, to_date):
        allowed = vatstatus.allowed_tax_codes_on(company, day)
        if allowed is not None and code not in allowed:
            raise NotVatRegisteredError(vatstatus.code_refusal_reason(company, code, day))

    figure = _check_amount(basis, signed=False)
    text = (
        description.strip()
        or f"Flytting av mva (kode {code}) fra {from_termin.label} til {to_termin.label}"
    )

    from_fy = await ledger_service.ensure_financial_year(db, company, from_date.year, on=from_date)
    to_fy = await ledger_service.ensure_financial_year(db, company, to_date.year, on=to_date)

    basis_account = await _resolve_reclass_account(
        db,
        company,
        chosen=account_number,
        default_number=TERMINFLYTTING_DEFAULT_ACCOUNTS[code],
    )
    tax = await ledger_service._resolve_tax_code(db, company, code)
    from_rate = posting.rate_on(tax, from_date)
    to_rate = posting.rate_on(tax, to_date)
    if from_rate != to_rate:
        raise InvalidAdjustmentError(
            f"mva-kode {code} har ulike satser på {from_date.isoformat()} og "
            f"{to_date.isoformat()}, og kan ikke flyttes direkte mellom disse datoene"
        )
    vat = posting.compute_tax(figure, from_rate)

    accounts = await ledger_service._accounts_by_number(db, company)
    clearing: Account | None = None
    if vat > ZERO:
        clearing = await kontoplan.ensure_seeded_account(
            db, company=company, number=OTHER_SHORT_TERM_DEBT_ACCOUNT
        )
        if not clearing.is_active:
            raise InactiveAccountError(
                f"konto {OTHER_SHORT_TERM_DEBT_ACCOUNT} er deaktivert. Aktiver den i kontoplanen "
                "for å føre mellomregning ved terminflytting"
            )

    known = MVA_CODES[code]
    is_output = known.kind is CodeKind.UTGAAENDE
    vat_account = accounts[OUTPUT_VAT_ACCOUNT if is_output else INPUT_VAT_ACCOUNT]

    def _build_side(*, removing: bool, label: str) -> list[TransactionLine]:
        # Output sale: removing debits revenue + 2700; adding credits revenue + 2700.
        # Input purchase: removing credits cost + 2710; adding debits cost + 2710.
        taxed_debit = removing if is_output else (not removing)
        taxed = _line("1", basis_account, figure, debit=taxed_debit, text=label)
        posting.set_tax_information(taxed, tax_code=tax, rate=from_rate, basis=figure, amount=vat)
        offset = _line("2", basis_account, figure, debit=not taxed_debit, text=label)
        side_lines = [taxed, offset]
        if vat > ZERO:
            assert clearing is not None  # noqa: S101 - ensured above when vat > 0
            side_lines.append(_line("3", vat_account, vat, debit=taxed_debit, text=label))
            side_lines.append(_line("4", clearing, vat, debit=not taxed_debit, text=label))
        return side_lines

    journal = await _journal(db, company)
    pair_ref = f"{_PAIR_PREFIX}{uuid.uuid4().hex[:12]}"

    from_label = f"{text} (ut av {from_termin.label})"[:255]
    to_label = f"{text} (inn i {to_termin.label})"[:255]

    from_tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, from_fy.year),
        financial_year=from_fy.year,
        period=from_date.month,
        transaction_date=from_date,
        gl_posting_date=from_date,
        description=from_label,
        voucher_type=TERMINFLYTTING_VOUCHER_TYPE,
        source_document_id=f"{pair_ref}:fra",
        created_by_user_id=created_by_user_id,
    )
    from_tx.lines = _build_side(removing=True, label=from_label)
    posting.post(from_tx)
    db.add(from_tx)
    await db.flush()

    to_tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, to_fy.year),
        financial_year=to_fy.year,
        period=to_date.month,
        transaction_date=to_date,
        gl_posting_date=to_date,
        description=to_label,
        voucher_type=TERMINFLYTTING_VOUCHER_TYPE,
        source_document_id=f"{pair_ref}:til",
        created_by_user_id=created_by_user_id,
    )
    to_tx.lines = _build_side(removing=False, label=to_label)
    posting.post(to_tx)
    db.add(to_tx)
    await db.flush()
    return from_tx, to_tx


def _pair_key(source_document_id: str | None) -> tuple[str, str] | None:
    if not source_document_id or not source_document_id.startswith(_PAIR_PREFIX):
        return None
    parts = source_document_id.rsplit(":", 1)
    if len(parts) != 2 or parts[1] not in {"fra", "til"}:
        return None
    return parts[0], parts[1]


async def reverse_term_transfer(
    db: AsyncSession, *, company: Company, voucher_pk: int, created_by_user_id: int | None
) -> tuple[Transaction, Transaction]:
    """Reverse both halves of a paired termin transfer atomically in their own periods."""
    anchor = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Transaction.id == voucher_pk,
            Journal.company_id == company.id,
            Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
            Transaction.voucher_type == TERMINFLYTTING_VOUCHER_TYPE,
        )
    )
    if anchor is None:
        raise AdjustmentNotFoundError("finner ikke terminflyttingen")
    if anchor.reverses_transaction_pk is not None:
        raise AlreadyReversedError("et reverseringsbilag kan ikke reverseres på nytt")
    parsed = _pair_key(anchor.source_document_id)
    if parsed is None:
        raise AdjustmentNotFoundError("finner ikke begge bilagene i terminflyttingen")
    pair_prefix, _ = parsed
    pair = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == TERMINFLYTTING_VOUCHER_TYPE,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.source_document_id.in_((f"{pair_prefix}:fra", f"{pair_prefix}:til")),
            )
            .order_by(Transaction.id)
        )
    )
    by_role: dict[str, Transaction] = {}
    for tx in pair:
        key = _pair_key(tx.source_document_id)
        if key is not None:
            by_role[key[1]] = tx
    from_tx = by_role.get("fra")
    to_tx = by_role.get("til")
    if from_tx is None or to_tx is None:
        raise AdjustmentNotFoundError("finner ikke begge bilagene i terminflyttingen")
    rev_from = await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=from_tx.id,
        created_by_user_id=created_by_user_id,
        allow_mvaj=True,
    )
    rev_to = await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=to_tx.id,
        created_by_user_id=created_by_user_id,
        allow_mvaj=True,
    )
    return rev_from, rev_to


@dataclass(frozen=True)
class Code6ReclassificationView:
    id: int
    voucher_no: str
    occurred_on: date
    termin_label: str
    tax_code: str
    basis: Decimal
    account_number: str
    account_description: str
    description: str
    is_reversal: bool
    reversed_by_id: int | None


@dataclass(frozen=True)
class TermTransferView:
    id: int
    from_voucher_id: int
    from_voucher_no: str
    from_date: date
    from_termin_label: str
    to_voucher_id: int
    to_voucher_no: str
    to_date: date
    to_termin_label: str
    tax_code: str
    side: str
    basis: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    description: str
    is_reversed: bool
    reversed_by_from_id: int | None
    reversed_by_to_id: int | None


def describe_code6_reclassification(
    company: Company, transaction: Transaction, reversed_by_id: int | None
) -> Code6ReclassificationView | None:
    taxed = next((ln for ln in transaction.lines if ln.tax_code is not None), None)
    if taxed is None or taxed.tax_code is None:
        return None
    base = taxed.tax_base or ZERO
    signed_base = -base if (taxed.debit or ZERO) > ZERO else base
    return Code6ReclassificationView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        termin_label=termin_for(_period_type(company), transaction.gl_posting_date).label,
        tax_code=taxed.tax_code.code,
        basis=signed_base,
        account_number=taxed.account.account_number,
        account_description=taxed.account.description,
        description=transaction.description,
        is_reversal=transaction.reverses_transaction_pk is not None,
        reversed_by_id=reversed_by_id,
    )


def describe_term_transfer(
    company: Company,
    from_tx: Transaction,
    to_tx: Transaction,
    *,
    reversed_by_from_id: int | None,
    reversed_by_to_id: int | None,
) -> TermTransferView | None:
    taxed = next((ln for ln in to_tx.lines if ln.tax_code is not None), None)
    if taxed is None or taxed.tax_code is None:
        return None
    code = taxed.tax_code.code
    known = MVA_CODES.get(code)
    side = known.kind.value if known is not None else "utgaaende"
    basis = taxed.tax_base or ZERO
    vat = (taxed.credit_tax_amount or ZERO) + (taxed.debit_tax_amount or ZERO)
    period_type = _period_type(company)
    from_termin = termin_for(period_type, from_tx.gl_posting_date)
    to_termin = termin_for(period_type, to_tx.gl_posting_date)
    suffix = f" (ut av {from_termin.label})"
    clean_desc = (
        from_tx.description.removesuffix(suffix)
        if from_tx.description.endswith(suffix)
        else from_tx.description
    )
    return TermTransferView(
        id=from_tx.id,
        from_voucher_id=from_tx.id,
        from_voucher_no=from_tx.transaction_id,
        from_date=from_tx.transaction_date,
        from_termin_label=from_termin.label,
        to_voucher_id=to_tx.id,
        to_voucher_no=to_tx.transaction_id,
        to_date=to_tx.transaction_date,
        to_termin_label=to_termin.label,
        tax_code=code,
        side=side,
        basis=basis,
        vat_amount=vat,
        account_number=taxed.account.account_number,
        account_description=taxed.account.description,
        description=clean_desc,
        is_reversed=reversed_by_from_id is not None or reversed_by_to_id is not None,
        reversed_by_from_id=reversed_by_from_id,
        reversed_by_to_id=reversed_by_to_id,
    )


async def list_reclassifications(
    db: AsyncSession, *, company: Company, financial_year: int
) -> tuple[list[TermTransferView], list[Code6ReclassificationView]]:
    """Return ``(term_transfers, code6_reclassifications)`` touching ``financial_year``."""
    code6_txs = list(
        await db.scalars(
            ledger_service._voucher_query()
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == KODE6_RECLASS_VOUCHER_TYPE,
                Transaction.financial_year == financial_year,
            )
            .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
        )
    )
    code6_reversals = await ledger_service._reversal_map(db, [t.id for t in code6_txs])
    code6_views = [
        view
        for t in code6_txs
        if (view := describe_code6_reclassification(company, t, code6_reversals.get(t.id)))
        is not None
    ]

    # Find pair tokens touching financial_year, then load both halves so cross-year
    # transfers (e.g. Nov-Dec -> Jan-Feb) display complete pair info in either year.
    matching_refs = list(
        await db.scalars(
            select(Transaction.source_document_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == TERMINFLYTTING_VOUCHER_TYPE,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.financial_year == financial_year,
                Transaction.source_document_id.is_not(None),
            )
        )
    )
    pair_prefixes = {parsed[0] for ref in matching_refs if (parsed := _pair_key(ref)) is not None}
    if not pair_prefixes:
        return [], code6_views

    wanted_refs = [f"{prefix}:{role}" for prefix in pair_prefixes for role in ("fra", "til")]
    pair_txs = list(
        await db.scalars(
            ledger_service._voucher_query()
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == TERMINFLYTTING_VOUCHER_TYPE,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.source_document_id.in_(wanted_refs),
            )
            .order_by(Transaction.id.desc())
        )
    )
    pair_reversals = await ledger_service._reversal_map(db, [t.id for t in pair_txs])
    grouped: dict[str, dict[str, Transaction]] = {}
    for tx in pair_txs:
        parsed = _pair_key(tx.source_document_id)
        if parsed is None:
            continue
        grouped.setdefault(parsed[0], {})[parsed[1]] = tx

    transfers: list[TermTransferView] = []
    for roles in grouped.values():
        from_tx = roles.get("fra")
        to_tx = roles.get("til")
        if from_tx is None or to_tx is None:
            continue
        transfer_view = describe_term_transfer(
            company,
            from_tx,
            to_tx,
            reversed_by_from_id=pair_reversals.get(from_tx.id),
            reversed_by_to_id=pair_reversals.get(to_tx.id),
        )
        if transfer_view is not None:
            transfers.append(transfer_view)
    transfers.sort(key=lambda item: (item.from_date, item.id), reverse=True)
    return transfers, code6_views
