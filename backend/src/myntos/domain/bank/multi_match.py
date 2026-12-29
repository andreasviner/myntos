"""1-to-many bank line matching across multiple customer or supplier invoices.

Customers frequently settle several invoices in one transfer, and businesses
regularly send a single batch payment covering multiple supplier bills. Before
this module, a single bank line could only settle one invoice because
``bank_statement_line.transaction_pk`` points to one voucher.

This module settles N open customer invoices (on account ``1500``) OR N open
supplier invoices (on account ``2400``) from one bank statement line in **one
balanced multi-line voucher**:

- Incoming bank line (``inn`` -> customer invoices):
  D ``1920`` Bank (full bank line amount) /
  K ``1500`` Kundefordringer per invoice (carrying that invoice's ``party_id``
  and ``settles_document_pk``).
- Outgoing bank line (``ut`` -> supplier invoices):
  D ``2400`` Leverandørgjeld per supplier invoice (carrying that supplier's
  ``party_id`` and ``settles_supplier_invoice_pk``) /
  K ``1920`` Bank (full bank line amount).

Because every sub-ledger line carries its own ``party_id`` and settlement link,
:func:`myntos.domain.faktura.payments.settlements`,
:func:`myntos.domain.leverandor.service.settlements`,
:func:`myntos.domain.ledger.statutory.subledger`, and
:func:`myntos.domain.ledger.posting.build_reversal` all work automatically to
the exact øre with no extra tables or driftable cached state.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.bank import account_booking as bank_account_booking
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import BankLineAlreadyMatchedError, BankMatchMismatchError
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.service._common import _MAX_PG_INT32
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.errors import (
    InvoiceNotFoundError,
    NotPayableError,
    PaymentExceedsOutstandingError,
    PaymentInFutureError,
)
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.faktura.service import get_document
from myntos.domain.ledger import kontoplan, landbruk, parties, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    CUSTOMER_ADVANCE_ACCOUNT,
    INVOICE_PAYMENT_VOUCHER_TYPE,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SUPPLIER_PAYMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InactiveAccountError,
    InvalidAccountNumberError,
    InvalidAmountError,
)
from myntos.domain.ledger.models import Account, Company, Party, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import (
    SupplierInvoiceNotFoundError,
    SupplierInvoiceNotPayableError,
)
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState

MAX_ALLOCATIONS = 100
_DESCRIPTION_LENGTH = 255


@dataclass(frozen=True)
class CustomerInvoiceAllocation:
    """How much of an incoming bank line settles one open customer invoice."""

    document_id: int
    amount: Decimal


@dataclass(frozen=True)
class SupplierInvoiceAllocation:
    """How much of a bank line settles one open supplier invoice (or credit note)."""

    supplier_invoice_id: int
    amount: Decimal


async def settle_multiple_invoices_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    customer_allocations: Sequence[CustomerInvoiceAllocation] = (),
    supplier_allocations: Sequence[SupplierInvoiceAllocation] = (),
    description: str | None = None,
    allow_overpayment: bool = False,
    overpayment_account_number: str | None = None,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> tuple[BankStatementLine, Transaction]:
    """Match one bank statement line across multiple open customer or supplier invoices."""
    line = await bank_service.get_line(db, company=company, line_pk=line_pk, for_update=True)

    if customer_allocations and supplier_allocations:
        raise BankMatchMismatchError(
            "velg enten kundefakturaer eller leverandørfakturaer, ikke begge i samme fordeling"
        )
    if not customer_allocations and not supplier_allocations:
        raise BankMatchMismatchError(
            "velg minst en faktura eller leverandørfaktura som banklinjen skal fordeles på"
        )
    if len(customer_allocations) > MAX_ALLOCATIONS or len(supplier_allocations) > MAX_ALLOCATIONS:
        raise BankMatchMismatchError(
            f"en banklinje kan fordeles på høyst {MAX_ALLOCATIONS} fakturaer i samme bilag"
        )

    if customer_allocations:
        return await _settle_customer_invoices(
            db,
            company=company,
            line=line,
            allocations=customer_allocations,
            description=description,
            allow_overpayment=allow_overpayment,
            overpayment_account_number=overpayment_account_number,
            created_by_user_id=created_by_user_id,
            today=today,
        )
    if allow_overpayment or (overpayment_account_number and overpayment_account_number.strip()):
        raise BankMatchMismatchError(
            "overbetaling med restkonto støttes bare ved innbetaling på kundefakturaer"
        )
    return await _settle_supplier_invoices(
        db,
        company=company,
        line=line,
        allocations=supplier_allocations,
        description=description,
        created_by_user_id=created_by_user_id,
        today=today,
    )


async def _resolve_overpayment_account(
    db: AsyncSession,
    *,
    company: Company,
    overpayment_account_number: str | None,
) -> Account:
    """Resolve and validate the credit account for a customer overpayment remainder.

    Defaults safely to ``2900`` (Forskudd fra kunder), auto-seeding standard
    NS 4102 accounts on demand while refusing locked VAT/bank/closing accounts
    and subledger control accounts ``1500``/``2400``.
    """
    target = (overpayment_account_number or "").replace("\x00", "").strip() or (
        CUSTOMER_ADVANCE_ACCOUNT
    )
    if (
        target
        in {
            RECEIVABLES_ACCOUNT,
            PAYABLES_ACCOUNT,
            BANK_ACCOUNT,
            CASH_ACCOUNT,
            CREDIT_CARD_ACCOUNT,
        }
        or target in kontoplan.LOCKED_ACCOUNTS
    ):
        raise InvalidAccountNumberError(
            f"konto {target} kan ikke brukes som restkonto for overbetaling. "
            "Velg for eksempel 2900 (Forskudd fra kunder), 7740 (Øreavrunding) eller "
            "3900 (Annen driftsinntekt)"
        )
    account = await bank_account_booking.ensure_eligible_account(
        db,
        company=company,
        account_number=target,
        segments=landbruk.segments_for(company),
    )
    if account.is_bank_account:
        raise InvalidAccountNumberError(
            f"konto {target} er en bankkonto og kan ikke brukes som restkonto for overbetaling"
        )
    return account


def _check_allocation_amount(amount: Decimal) -> Decimal:
    checked = ledger_service._check_gross(amount)
    if not checked.is_finite() or abs(checked.adjusted()) > 15:
        raise InvalidAmountError("beløpet er for stort")
    return checked


async def _settle_customer_invoices(
    db: AsyncSession,
    *,
    company: Company,
    line: BankStatementLine,
    allocations: Sequence[CustomerInvoiceAllocation],
    description: str | None,
    created_by_user_id: int | None,
    today: date | None,
    allow_overpayment: bool = False,
    overpayment_account_number: str | None = None,
) -> tuple[BankStatementLine, Transaction]:
    seen_ids: set[int] = set()
    checked: list[tuple[int, Decimal]] = []
    for alloc in allocations:
        if alloc.document_id in seen_ids:
            raise BankMatchMismatchError(
                "samme faktura kan ikke velges to ganger i samme fordeling"
            )
        seen_ids.add(alloc.document_id)
        checked.append((alloc.document_id, _check_allocation_amount(alloc.amount)))

    # Lock in ascending id order so concurrent payments cannot deadlock or race
    # past the remaining-open check.
    ordered_ids = sorted(seen_ids)
    if any(doc_id < 1 or doc_id > _MAX_PG_INT32 for doc_id in ordered_ids):
        raise InvoiceNotFoundError("finner ikke fakturaen")
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id.in_(ordered_ids), SalesDocument.company_id == company.id)
        .order_by(SalesDocument.id.asc())
        .with_for_update()
    )

    # Resolve every document inside ``company`` before judging line state so a
    # sibling company's invoice id always answers 404.
    docs: list[SalesDocument] = []
    for doc_id, _ in checked:
        docs.append(
            await get_document(db, company=company, document_pk=doc_id, populate_existing=True)
        )

    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if line.direction is not CashFlowDirection.INN:
        raise BankMatchMismatchError(
            "banklinjen er en utbetaling, og kundefakturaer gjøres bare opp mot innbetalinger"
        )
    if line.booking_date > (today or faktura_payments.today_in_norway()):
        raise PaymentInFutureError(
            f"datoen {line.booking_date:%d.%m.%Y} er fram i tid. Registrer innbetalingen på "
            "dagen pengene kom, slik kontoutskriften viser det"
        )

    for doc in docs:
        if doc.is_credit_note:
            raise NotPayableError(
                "en kreditnota betales ikke inn: det er selskapet som skylder kunden pengene"
            )
        if not doc.is_issued:
            raise NotPayableError(
                "fakturaen er ikke utstedt ennå, så kunden skylder ingenting på den"
            )
        if doc.currency_code != "NOK":
            raise BankMatchMismatchError(
                f"faktura {doc.document_number} er utstedt i {doc.currency_code} og kan ikke "
                "samleavstemmes som NOK-beløp. Registrer innbetalingen direkte på fakturaen for "
                "korrekt valutakurs og agio/disagio"
            )

    settled = await faktura_payments.settlements(db, company=company, documents=docs)
    for doc, (_, amount) in zip(docs, checked, strict=True):
        st = settled.get(doc.id)
        assert st is not None  # noqa: S101 - every issued faktura has a settlement
        if st.state is PaymentState.KREDITERT:
            raise NotPayableError(
                f"faktura {doc.document_number} er kreditert, så kunden skylder ingenting på den"
            )
        if st.state is PaymentState.TAPSFORT:
            raise NotPayableError(
                f"faktura {doc.document_number} er tapsført. Reverser tapsføringen dersom "
                "kunden likevel har betalt"
            )
        if amount > st.outstanding:
            if st.outstanding <= ZERO:
                raise PaymentExceedsOutstandingError(
                    f"faktura {doc.document_number} er allerede betalt"
                )
            raise PaymentExceedsOutstandingError(
                f"det står {_kroner(st.outstanding)} kr igjen på faktura {doc.document_number}, "
                f"og tildelt beløp er {_kroner(amount)} kr"
            )

    allocated_total = sum((amount for _, amount in checked), ZERO)
    remainder = (line.amount - allocated_total).quantize(posting.ORE)
    overpayment_enabled = allow_overpayment or bool((overpayment_account_number or "").strip())
    if remainder < ZERO or (remainder > ZERO and not overpayment_enabled):
        raise BankMatchMismatchError(
            f"summen av fordelingen ({_kroner(allocated_total)} kr) må være nøyaktig lik "
            f"banklinjen ({_kroner(line.amount)} kr)"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, line.booking_date.year, on=line.booking_date
    )
    journal = await ledger_service._cash_journal(db, company)
    overpayment_account: Account | None = None
    if remainder > ZERO:
        overpayment_account = await _resolve_overpayment_account(
            db,
            company=company,
            overpayment_account_number=overpayment_account_number,
        )
    accounts = await ledger_service._accounts_by_number(db, company)
    bank_gl = (await bank_service._payment_account_for_line(db, line)) or BANK_ACCOUNT
    for number in (bank_gl, RECEIVABLES_ACCOUNT):
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
    if not accounts[bank_gl].is_active:
        raise InactiveAccountError(
            f"konto {bank_gl} er deaktivert. Aktiver den i kontoplanen, eller velg en annen konto"
        )

    numbers = ", ".join(doc.document_number or str(doc.id) for doc in docs)
    default_desc = f"Innbetaling faktura {numbers}"
    voucher_desc = ((description or "").replace("\x00", "").strip() or default_desc)[
        :_DESCRIPTION_LENGTH
    ]

    voucher_lines: list[TransactionLine] = [
        TransactionLine(
            account=accounts[bank_gl],
            description=voucher_desc,
            debit=line.amount,
            credit=ZERO,
        )
    ]
    resolved_parties_by_id: dict[int, Party] = {}
    for doc, (_, amount) in zip(docs, checked, strict=True):
        party = (
            None
            if doc.party_id is None
            else await parties.get_party(db, company=company, party_pk=doc.party_id)
        )
        if party is not None:
            resolved_parties_by_id[party.id] = party
        line_desc = f"Innbetaling faktura {doc.document_number}, {doc.buyer_name}"[
            :_DESCRIPTION_LENGTH
        ]
        voucher_lines.append(
            TransactionLine(
                account=accounts[RECEIVABLES_ACCOUNT],
                party=party,
                description=line_desc,
                debit=ZERO,
                credit=amount,
                settles_document_pk=doc.id,
            )
        )

    if remainder > ZERO and overpayment_account is not None:
        # Attach customer party on 2900 (Forskudd fra kunder) when all settled
        # invoices belong to one customer, matching record_invoice_payment and
        # SAF-T _CUSTOMER_ADVANCE_ACCOUNTS rules.
        overpay_party = (
            next(iter(resolved_parties_by_id.values()))
            if overpayment_account.account_number == CUSTOMER_ADVANCE_ACCOUNT
            and len(resolved_parties_by_id) == 1
            else None
        )
        overpay_desc = (
            f"Forskudd fra kunde (overbetaling), {voucher_desc}"
            if overpayment_account.account_number == CUSTOMER_ADVANCE_ACCOUNT
            else f"Overbetaling / restbeløp, {voucher_desc}"
        )[:_DESCRIPTION_LENGTH]
        voucher_lines.append(
            TransactionLine(
                account=overpayment_account,
                party=overpay_party,
                description=overpay_desc,
                debit=ZERO,
                credit=remainder,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=line.booking_date.month,
        transaction_date=line.booking_date,
        gl_posting_date=line.booking_date,
        description=voucher_desc,
        voucher_type=INVOICE_PAYMENT_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = ledger_service._numbered(voucher_lines)
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    await bank_service._link(
        db, line, transaction, kind=bank_service.MATCH_CREATED, user_id=created_by_user_id
    )
    return line, transaction


async def _settle_supplier_invoices(
    db: AsyncSession,
    *,
    company: Company,
    line: BankStatementLine,
    allocations: Sequence[SupplierInvoiceAllocation],
    description: str | None,
    created_by_user_id: int | None,
    today: date | None,
) -> tuple[BankStatementLine, Transaction]:
    seen_ids: set[int] = set()
    checked: list[tuple[int, Decimal]] = []
    for alloc in allocations:
        if alloc.supplier_invoice_id in seen_ids:
            raise BankMatchMismatchError(
                "samme leverandørfaktura kan ikke velges to ganger i samme fordeling"
            )
        seen_ids.add(alloc.supplier_invoice_id)
        checked.append((alloc.supplier_invoice_id, _check_allocation_amount(alloc.amount)))

    ordered_ids = sorted(seen_ids)
    if any(inv_id < 1 or inv_id > _MAX_PG_INT32 for inv_id in ordered_ids):
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")
    # Lock matching Completed PSD2 instructions BEFORE SupplierInvoice and Journal
    # so lock order stays BankStatementLine -> BankPaymentInstruction -> SupplierInvoice -> Journal.
    locked_psd2 = await bank_service._lock_matching_psd2_instructions(
        db, company=company, line=line
    )
    await db.execute(
        select(SupplierInvoice.id)
        .where(SupplierInvoice.id.in_(ordered_ids), SupplierInvoice.company_id == company.id)
        .order_by(SupplierInvoice.id.asc())
        .with_for_update()
    )

    invs: list[SupplierInvoice] = []
    for inv_id, _ in checked:
        invs.append(
            await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=inv_id, populate_existing=True
            )
        )

    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")

    kinds = {inv.is_credit_note for inv in invs}
    if len(kinds) > 1:
        raise BankMatchMismatchError(
            "leverandørfakturaer og leverandørkreditnotaer kan ikke blandes i samme fordeling"
        )
    is_credit_note = next(iter(kinds))
    expected_direction = CashFlowDirection.INN if is_credit_note else CashFlowDirection.UT
    if line.direction is not expected_direction:
        if is_credit_note:
            raise BankMatchMismatchError(
                "banklinjen er en utbetaling, mens tilbakebetaling av leverandørkreditnota "
                "gir penger inn"
            )
        raise BankMatchMismatchError(
            "banklinjen er en innbetaling, og betaling av leverandørfakturaer gir penger ut"
        )

    as_of = today or leverandor_service.today_in_norway()
    if line.booking_date > as_of:
        raise PaymentInFutureError(
            "betalingsdatoen kan ikke ligge fram i tid. Registrer betalingen når pengene har "
            "gått fra kontoen"
        )

    settled = await leverandor_service.settlements(db, company=company, invoices=invs, today=as_of)
    for inv, (_, amount) in zip(invs, checked, strict=True):
        if inv.currency != "NOK":
            raise BankMatchMismatchError(
                f"leverandørfaktura {inv.invoice_number} er i {inv.currency} og kan ikke "
                "samleavstemmes som NOK-beløp. Registrer betalingen direkte på leverandørfakturaen "
                "for korrekt valutakurs og agio/disagio"
            )
        st = settled[inv.id]
        if st.payment_state is SupplierPaymentState.REVERSERT:
            raise SupplierInvoiceNotPayableError(
                f"leverandørfaktura {inv.invoice_number} er reversert og kan ikke betales"
            )
        if st.outstanding <= ZERO:
            raise SupplierInvoiceNotPayableError(
                f"leverandørfaktura {inv.invoice_number} er allerede betalt i sin helhet"
            )
        if amount > st.outstanding:
            raise PaymentExceedsOutstandingError(
                f"beløpet ({_kroner(amount)} kr) er høyere enn det som står igjen på "
                f"leverandørfaktura {inv.invoice_number} ({_kroner(st.outstanding)} kr)"
            )
        from myntos.domain.attestering import service as attestering_service

        await attestering_service.assert_supplier_invoice_approved_for_payment(db, company, inv)

    allocated_total = sum((amount for _, amount in checked), ZERO)
    if allocated_total != line.amount:
        raise BankMatchMismatchError(
            f"summen av fordelingen ({_kroner(allocated_total)} kr) må være nøyaktig lik "
            f"banklinjen ({_kroner(line.amount)} kr)"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, line.booking_date.year, on=line.booking_date
    )
    journal = await ledger_service._cash_journal(db, company)
    accounts = await ledger_service._accounts_by_number(db, company)
    bank_gl = (await bank_service._payment_account_for_line(db, line)) or BANK_ACCOUNT
    for number in (bank_gl, PAYABLES_ACCOUNT):
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
    if not accounts[bank_gl].is_active:
        raise InactiveAccountError(
            f"konto {bank_gl} er deaktivert. Aktiver den i kontoplanen, eller velg en annen konto"
        )

    numbers = ", ".join(inv.invoice_number for inv in invs)
    default_desc = (
        f"Tilbakebetaling leverandørkreditnota {numbers}"
        if is_credit_note
        else f"Betaling leverandørfaktura {numbers}"
    )
    voucher_desc = ((description or "").replace("\x00", "").strip() or default_desc)[
        :_DESCRIPTION_LENGTH
    ]

    voucher_lines: list[TransactionLine] = []
    if is_credit_note:
        voucher_lines.append(
            TransactionLine(
                account=accounts[bank_gl],
                description=voucher_desc,
                debit=line.amount,
                credit=ZERO,
            )
        )
        for inv, (_, amount) in zip(invs, checked, strict=True):
            line_desc = (
                f"Tilbakebetaling leverandørkreditnota {inv.invoice_number}, {inv.party.name}"
            )[:_DESCRIPTION_LENGTH]
            voucher_lines.append(
                TransactionLine(
                    account=accounts[PAYABLES_ACCOUNT],
                    party=inv.party,
                    description=line_desc,
                    debit=ZERO,
                    credit=amount,
                    settles_supplier_invoice_pk=inv.id,
                )
            )
    else:
        for inv, (_, amount) in zip(invs, checked, strict=True):
            line_desc = f"Betaling leverandørfaktura {inv.invoice_number}, {inv.party.name}"[
                :_DESCRIPTION_LENGTH
            ]
            voucher_lines.append(
                TransactionLine(
                    account=accounts[PAYABLES_ACCOUNT],
                    party=inv.party,
                    description=line_desc,
                    debit=amount,
                    credit=ZERO,
                    settles_supplier_invoice_pk=inv.id,
                )
            )
        voucher_lines.append(
            TransactionLine(
                account=accounts[bank_gl],
                description=voucher_desc,
                debit=ZERO,
                credit=line.amount,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=line.booking_date.month,
        transaction_date=line.booking_date,
        gl_posting_date=line.booking_date,
        description=voucher_desc,
        voucher_type=SUPPLIER_PAYMENT_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = ledger_service._numbered(voucher_lines)
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    await bank_service._link(
        db, line, transaction, kind=bank_service.MATCH_CREATED, user_id=created_by_user_id
    )
    await bank_service._mark_matching_psd2_instruction_settled(
        db,
        company=company,
        line=line,
        transaction=transaction,
        locked_instructions=locked_psd2,
    )
    return line, transaction
