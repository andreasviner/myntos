"""Booking a customs declaration's import VAT, and reversing it again.

Booking posts the import VAT and, unless it is already on an invoice in the books,
the cost of duty and freight. That cost is owed to somebody. A supplier the person
names gets it on 2400 with the supplier on the line, so the supplier ledger and the
account agree. Until somebody knows who it is, it waits on 2990: 2400 without a
supplier is a debt the supplier ledger does not have, and SAF-T shows the gap.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.formatting import format_kroner
from myntos.domain.ledger import kontoplan, parties, period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OTHER_SHORT_TERM_DEBT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.lookups import write_voucher_explanation
from myntos.domain.ledger.models import (
    Account,
    Company,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor.errors import NotASupplierError
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.skatt_ekstra._common import (
    ZERO,
    ensure_bilag_journal,
    ensure_import_vat_account,
    has_nul_byte,
)
from myntos.domain.skatt_ekstra.errors import (
    CustomsBasisUnclearError,
    CustomsDeclarationStateError,
    CustomsSupplierRequiredError,
    InvalidCustomsDeclarationError,
)
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.skatt_ekstra.toll.basis import basis_explanation, basis_source
from myntos.domain.skatt_ekstra.toll.crud import get_declaration
from myntos.domain.skatt_ekstra.toll.types import (
    CUSTOMS_VOUCHER_TYPE,
    DEDUCTIBLE_CUSTOMS_CODES,
    UNBOOKED_CUSTOMS_STATUSES,
)

#: The fewest characters the reason for a reversal may have, as for the other
#: vouchers a person reverses (bokføringsforskriften § 5-12).
MIN_REVERSAL_REASON = 10

_BLOCKED_VAT_ACCOUNTS: frozenset[str] = frozenset(
    {
        OUTPUT_VAT_ACCOUNT,
        INPUT_VAT_ACCOUNT,
        IMPORT_INPUT_VAT_ACCOUNT,
        VAT_SETTLEMENT_ACCOUNT,
    }
)
_BLOCKED_COST_ACCOUNTS: frozenset[str] = _BLOCKED_VAT_ACCOUNTS | frozenset(
    {RECEIVABLES_ACCOUNT, PAYABLES_ACCOUNT}
)


def _active(account: Account) -> Account:
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {account.account_number} er deaktivert. Aktiver den i kontoplanen, eller "
            "velg en annen"
        )
    return account


def _require_active_account(accounts: dict[str, Account], number: str, label: str) -> Account:
    cleaned = number.strip()
    account = accounts.get(cleaned)
    if account is None:
        raise InvalidCustomsDeclarationError(f"{label} {cleaned!r} finnes ikke i kontoplanen")
    return _active(account)


async def _supplier(db: AsyncSession, company: Company, party_pk: int) -> Party:
    party = await parties.get_party(db, company=company, party_pk=party_pk)
    if party.party_type is not PartyType.LEVERANDOR:
        raise NotASupplierError(
            f"«{party.name}» er registrert som kunde, ikke leverandør. "
            "Opprett eller velg en leverandør"
        )
    return party


async def _creditor_account(
    db: AsyncSession,
    company: Company,
    accounts: dict[str, Account],
    *,
    contra_account_number: str | None,
    supplier: Party | None,
) -> Account:
    """The account that says who duty and freight are owed to.

    An account asked for by number is used or refused, never exchanged for another.
    A caller who names neither an account nor a supplier gets 2990, which is not in a
    new chart of accounts and is therefore added the first time.
    """
    number = (contra_account_number or "").strip() or None
    if supplier is not None:
        if number not in (None, PAYABLES_ACCOUNT):
            raise InvalidCustomsDeclarationError(
                f"det som skyldes en leverandør, føres på konto {PAYABLES_ACCOUNT}, ikke "
                f"{number}. Utelat enten motkontoen eller leverandøren"
            )
        return _require_active_account(accounts, PAYABLES_ACCOUNT, "motkonto")
    if number in (None, OTHER_SHORT_TERM_DEBT_ACCOUNT):
        return _active(
            await kontoplan.ensure_seeded_account(
                db, company=company, number=OTHER_SHORT_TERM_DEBT_ACCOUNT
            )
        )
    if number == PAYABLES_ACCOUNT:
        raise CustomsSupplierRequiredError(
            f"konto {PAYABLES_ACCOUNT} er leverandørgjeld, så oppgi hvem som skal ha betalt "
            "(supplier_party_id). Vet du det ikke ennå, utelat motkontoen, så føres beløpet på "
            f"konto {OTHER_SHORT_TERM_DEBT_ACCOUNT}"
        )
    if number == RECEIVABLES_ACCOUNT:
        raise InvalidCustomsDeclarationError(
            f"konto {RECEIVABLES_ACCOUNT} er kundefordringer og kan ikke være motkonto for toll "
            "og frakt"
        )
    if number in _BLOCKED_VAT_ACCOUNTS:
        raise InvalidCustomsDeclarationError(
            f"konto {number} er en mva-konto og kan ikke være motkonto for toll og frakt"
        )
    return _require_active_account(accounts, number, "motkonto")


async def book_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_id: int,
    cost_account_number: str = "4000",
    contra_account_number: str | None = None,
    supplier_party_pk: int | None = None,
    book_freight_duty: bool = True,
    created_by_user_id: int | None = None,
) -> tuple[CustomsDeclaration, Transaction]:
    """Post a balanced ``BILAG`` reverse-charge import VAT voucher for a customs declaration.

    Enforces period locks, open financial year, and VAT registration status on
    ``declaration_date``. Uses ``2711`` / ``2700`` for deductible import VAT
    (codes 81 and 83), ``cost_account`` / ``2700`` for non-deductible import VAT
    (codes 82 and 84), and a memo basis pair carrying SAF-T ``TaxInformation`` so
    the MVA-melding picks up codes 81-85 accurately without inflating cost of goods.

    The basis is ``vat_basis_nok`` (value plus duty and charges, or the complete
    basis that was given). ``book_freight_duty=False`` leaves out the cost of duty
    and freight when it is already booked from the forwarder's or Tolletaten's own
    invoice. The duty still counts in the VAT basis. Otherwise the cost is owed to
    ``supplier_party_pk``, or stands on 2990 until somebody knows who it is owed to.

    A declaration whose voucher was reversed can be booked again, and the new voucher
    points back at the one it replaces.
    """
    decl = await get_declaration(
        db, company=company, declaration_id=declaration_id, for_update=True
    )
    if decl.status not in UNBOOKED_CUSTOMS_STATUSES:
        raise CustomsDeclarationStateError(
            f"tolldeklarasjon {decl.declaration_number} er allerede bokført. Reverser bilaget "
            "først hvis den skal bokføres på nytt"
        )
    if not vatstatus.registered_on(company, decl.declaration_date):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {decl.declaration_date.isoformat()}, og kan "
            "ikke bokføre innførselsmva med kode 81-85"
        )
    supplier = (
        None if supplier_party_pk is None else await _supplier(db, company, supplier_party_pk)
    )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, decl.declaration_date.year, on=decl.declaration_date
    )
    await period_locks.require_period_open(db, company=company, on=decl.declaration_date)
    vat_basis = decl.vat_basis_nok
    if vat_basis is None:
        raise CustomsBasisUnclearError(
            f"oppgi hvor mye av {format_kroner(decl.freight_duty_nok)} kr i frakt og toll som er "
            "toll og andre avgifter. De skal med i mva-grunnlaget, og frakt skal ikke"
        )

    accounts = await ledger_service._accounts_by_number(db, company)
    cleaned_cost_no = cost_account_number.strip()
    if cleaned_cost_no in _BLOCKED_COST_ACCOUNTS:
        raise InvalidCustomsDeclarationError(
            f"konto {cleaned_cost_no} kan ikke brukes som kostnadskonto for tolldeklarasjon"
        )
    cost_account = _require_active_account(accounts, cleaned_cost_no, "kostnadskonto")
    output_vat = _require_active_account(accounts, OUTPUT_VAT_ACCOUNT, "utgående mva-konto")

    tax_code = await ledger_service._resolve_tax_code(db, company, decl.mva_code)
    rate = posting.rate_on(tax_code, decl.declaration_date)
    vat_amount = posting.compute_tax(vat_basis, rate)

    lines: list[TransactionLine] = []

    def add(
        account: Account,
        description: str,
        *,
        debit: Decimal = ZERO,
        credit: Decimal = ZERO,
        party: Party | None = None,
    ) -> TransactionLine:
        line = TransactionLine(
            record_id=str(len(lines) + 1),
            account=account,
            party=party,
            description=description[:255],
            debit=debit,
            credit=credit,
        )
        lines.append(line)
        return line

    basis_line = add(
        cost_account,
        f"Mva-grunnlag kode {decl.mva_code}: {decl.declaration_number} ({basis_explanation(decl)})",
        debit=vat_basis,
    )
    posting.set_tax_information(
        basis_line,
        tax_code=tax_code,
        rate=rate,
        basis=vat_basis,
        amount=vat_amount,
    )
    # Memo clearing credit on the same cost account so the foreign supplier
    # invoice's cost booking is not doubled in P&L.
    add(cost_account, f"Motpost mva-grunnlag {decl.declaration_number}", credit=vat_basis)

    if vat_amount > ZERO:
        if decl.mva_code in DEDUCTIBLE_CUSTOMS_CODES:
            add(
                _active(await ensure_import_vat_account(db, company)),
                f"Fradrag innførselsmva kode {decl.mva_code}",
                debit=vat_amount,
            )
        else:
            add(
                cost_account,
                f"Ikke fradragsberettiget innførselsmva kode {decl.mva_code}",
                debit=vat_amount,
            )
        add(output_vat, f"Beregnet innførselsmva kode {decl.mva_code}", credit=vat_amount)

    if book_freight_duty and decl.freight_duty_nok > ZERO:
        creditor_account = await _creditor_account(
            db,
            company,
            accounts,
            contra_account_number=contra_account_number,
            supplier=supplier,
        )
        add(
            cost_account,
            f"Toll og fraktavgift, deklarasjon {decl.declaration_number}",
            debit=decl.freight_duty_nok,
        )
        add(
            creditor_account,
            f"Skyldig toll/frakt, deklarasjon {decl.declaration_number}",
            credit=decl.freight_duty_nok,
            party=supplier,
        )

    journal = await ensure_bilag_journal(db, company)
    tx_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_no,
        financial_year=financial_year.year,
        period=decl.declaration_date.month,
        transaction_date=decl.declaration_date,
        gl_posting_date=decl.declaration_date,
        description=(
            f"Innførselsmva deklarasjon {decl.declaration_number} ({decl.supplier_name})"[:255]
        ),
        voucher_type=CUSTOMS_VOUCHER_TYPE,
        source_document_id=decl.declaration_number,
        # Null the first time. After a reversal it is the voucher this one replaces.
        corrects_transaction_pk=decl.transaction_pk,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()

    decl.vat_amount_nok = vat_amount
    decl.status = "bokfort"
    decl.transaction_pk = tx.id
    await db.flush()
    return decl, tx


async def reverse_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_id: int,
    explanation: str,
    created_by_user_id: int | None = None,
) -> tuple[CustomsDeclaration, Transaction]:
    """Undo a booked declaration by posting the mirror of its voucher, with a written reason.

    The reversal lands on the voucher's own date, so a closed year and a locked month
    refuse it. The declaration keeps its row, its number and ``transaction_pk`` (the
    voucher that was reversed), and can be corrected and booked again.
    """
    if has_nul_byte(explanation):
        raise InvalidCustomsDeclarationError("feltet inneholder ugyldige tegn")
    reason = explanation.strip()
    if len(reason) < MIN_REVERSAL_REASON:
        raise InvalidCustomsDeclarationError(
            f"begrunnelsen for reversering må være minst {MIN_REVERSAL_REASON} tegn "
            "(bokføringsforskriften § 5-12)"
        )
    decl = await get_declaration(
        db, company=company, declaration_id=declaration_id, for_update=True
    )
    if decl.status != "bokfort" or decl.transaction_pk is None:
        raise CustomsDeclarationStateError(
            f"tolldeklarasjon {decl.declaration_number} er ikke bokført, så det er ikke noe å "
            "reversere"
        )
    reversal = await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=decl.transaction_pk,
        created_by_user_id=created_by_user_id,
        allow_customs=True,
    )
    await write_voucher_explanation(db, company, reversal, reason)
    if basis_source(decl) == "uten_avgifter":
        # Booked before duty counted in the basis. Nobody has said how much of the mixed
        # amount is duty, so it is asked before the declaration is booked again.
        decl.vat_basis_nok = None
    decl.status = "reversert"
    await db.flush()
    return decl, reversal
