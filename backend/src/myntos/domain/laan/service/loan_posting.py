"""Loan event ledger posting and reversals (drawdown, expansion, instalments, interest)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.laan import schedule as schedule_engine
from myntos.domain.laan.errors import InvalidLoanDataError, LoanStateError
from myntos.domain.laan.models import (
    CompanyLoan,
    CompanyLoanEvent,
    LoanEventType,
    LoanInterestSettlement,
    LoanStatus,
)
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    ACCRUED_INTEREST_ACCOUNT,
    BANK_ACCOUNT,
    BANK_FEE_ACCOUNT,
    LOAN_DRAWDOWN_VOUCHER_TYPE,
    LOAN_EXPANSION_VOUCHER_TYPE,
    LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE,
    LOAN_INSTALMENT_VOUCHER_TYPE,
    LOAN_INTEREST_VOUCHER_TYPE,
)
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import Company, Party, Transaction, TransactionLine

from ._common import (
    ORE,
    ZERO,
    _check_explanation,
    _check_money,
    _ensure_known_active_account,
    _laan_journal,
    _lock_open_company,
    _reject_control_chars,
    _resolve_interest_account_for_posting,
    _resolve_liability_account_for_posting,
    _resolve_payment_account,
)
from .loans import _loan_metrics, _sync_loan_status, get_loan_event_row, get_loan_row


async def book_drawdown(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    event_date: date | None = None,
    payment_account: str = BANK_ACCOUNT,
    description: str | None = None,
    booked_by_user_id: int | None = None,
) -> tuple[CompanyLoan, CompanyLoanEvent, Transaction]:
    company = await _lock_open_company(db, company)
    _reject_control_chars(description, multiline=True)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke motta ny utbetaling")
    if loan.principal_amount <= ZERO:
        raise LoanStateError(
            "lånet har opprinnelig hovedstol 0,00 kr. Bruk utvidelse av lån i stedet"
        )
    active_drawdown = loan.drawdown_transaction_pk is not None or any(
        ev.event_type == LoanEventType.UTBETALING.value and ev.reversal_transaction_pk is None
        for ev in loan.events
    )
    if active_drawdown:
        raise LoanStateError("utbetalingen for dette lånet er allerede bokført")

    posting_date = event_date or loan.start_date
    financial_year = await ledger_service.ensure_financial_year(
        db, company, posting_date.year, on=posting_date
    )
    bank_acc = await _resolve_payment_account(db, company=company, payment_account=payment_account)
    liability_acc = await _resolve_liability_account_for_posting(
        db, company=company, account_number=loan.liability_account_number
    )
    party: Party | None = None
    if loan.party_id is not None:
        party = await db.scalar(
            select(Party).where(Party.id == loan.party_id, Party.company_id == company.id)
        )

    journal = await _laan_journal(db, company)
    cleaned_desc = (description or "").strip()
    voucher_text = (cleaned_desc or f"Låneutbetaling: {loan.name} ({loan.lender_name})")[:255]
    amount = loan.principal_amount.quantize(ORE)

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=posting_date.month,
        transaction_date=posting_date,
        gl_posting_date=posting_date,
        description=voucher_text,
        voucher_type=LOAN_DRAWDOWN_VOUCHER_TYPE,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=bank_acc,
            description=voucher_text,
            debit=amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=liability_acc,
            party=party,
            description=voucher_text,
            debit=ZERO,
            credit=amount,
        ),
    ]
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"Utbetaling av lån «{loan.name}» fra {loan.lender_name}, hovedstol {amount:.2f} kr "
        f"mot konto {liability_acc.account_number}.",
    )

    event = CompanyLoanEvent(
        company_id=company.id,
        loan_id=loan.id,
        event_type=LoanEventType.UTBETALING.value,
        event_date=posting_date,
        principal_amount=amount,
        interest_amount=ZERO,
        fee_amount=ZERO,
        total_amount=amount,
        settlement_mode=LoanInterestSettlement.BANK.value,
        interest_account_number=None,
        transaction_pk=tx.id,
        created_by_user_id=booked_by_user_id,
    )
    loan.drawdown_transaction_pk = tx.id
    db.add(event)
    loan.events.append(event)
    await db.flush()
    return loan, event, tx


async def book_expansion(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    event_date: date,
    amount: Decimal,
    payment_account: str = BANK_ACCOUNT,
    description: str | None = None,
    booked_by_user_id: int | None = None,
) -> tuple[CompanyLoan, CompanyLoanEvent, Transaction]:
    """Post an additional borrowing (utvidelse) increasing an existing loan's balance."""
    company = await _lock_open_company(db, company)
    _reject_control_chars(description, multiline=True)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke utvides")

    expansion_amount = _check_money(amount, label="beløp", allow_zero=False)
    _, principal_expanded, _, _, _, _, _, _ = _loan_metrics(loan)
    if loan.principal_amount + principal_expanded + expansion_amount > schedule_engine.MAX_MONEY:
        raise InvalidLoanDataError("beløpet er for stort")
    financial_year = await ledger_service.ensure_financial_year(
        db, company, event_date.year, on=event_date
    )
    bank_acc = await _resolve_payment_account(db, company=company, payment_account=payment_account)
    liability_acc = await _resolve_liability_account_for_posting(
        db, company=company, account_number=loan.liability_account_number
    )
    party: Party | None = None
    if loan.party_id is not None:
        party = await db.scalar(
            select(Party).where(Party.id == loan.party_id, Party.company_id == company.id)
        )

    journal = await _laan_journal(db, company)
    cleaned_desc = (description or "").strip()
    voucher_text = (cleaned_desc or f"Utvidelse av lån: {loan.name} ({loan.lender_name})")[:255]

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=event_date.month,
        transaction_date=event_date,
        gl_posting_date=event_date,
        description=voucher_text,
        voucher_type=LOAN_EXPANSION_VOUCHER_TYPE,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=bank_acc,
            description=voucher_text,
            debit=expansion_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=liability_acc,
            party=party,
            description=voucher_text,
            debit=ZERO,
            credit=expansion_amount,
        ),
    ]
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"Utvidelse av lån «{loan.name}» ({loan.lender_name}) med {expansion_amount:.2f} kr "
        f"mot konto {liability_acc.account_number}.",
    )

    event = CompanyLoanEvent(
        company_id=company.id,
        loan_id=loan.id,
        event_type=LoanEventType.UTVIDELSE.value,
        event_date=event_date,
        principal_amount=expansion_amount,
        interest_amount=ZERO,
        fee_amount=ZERO,
        total_amount=expansion_amount,
        settlement_mode=LoanInterestSettlement.BANK.value,
        interest_account_number=None,
        transaction_pk=tx.id,
        created_by_user_id=booked_by_user_id,
    )
    db.add(event)
    loan.events.append(event)
    _sync_loan_status(loan)
    await db.flush()
    return loan, event, tx


async def book_instalment(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    event_date: date,
    principal_amount: Decimal,
    interest_amount: Decimal,
    fee_amount: Decimal = ZERO,
    event_type: LoanEventType = LoanEventType.TERMIN,
    payment_account: str = BANK_ACCOUNT,
    interest_account_number: str | None = None,
    description: str | None = None,
    booked_by_user_id: int | None = None,
    allow_duplicate: bool = False,
) -> tuple[CompanyLoan, CompanyLoanEvent, Transaction]:
    company = await _lock_open_company(db, company)
    _reject_control_chars(description, multiline=True)
    _reject_control_chars(interest_account_number)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke bokføre flere betalinger")
    if event_type not in (LoanEventType.TERMIN, LoanEventType.EKSTRA_AVDRAG):
        raise InvalidLoanDataError("bruk termin eller ekstra_avdrag ved bokføring av nedbetaling")

    principal = _check_money(principal_amount, label="avdrag", allow_zero=True)
    interest = _check_money(interest_amount, label="renter", allow_zero=True)
    fee = _check_money(fee_amount, label="gebyr", allow_zero=True)
    total = principal + interest + fee
    if total <= ZERO:
        raise InvalidLoanDataError("summen av avdrag, renter og gebyr må være større enn null")
    if total > schedule_engine.MAX_MONEY:
        raise InvalidLoanDataError("beløpet er for stort")

    if not allow_duplicate:
        for ev in loan.events:
            if ev.reversal_transaction_pk is not None:
                continue
            if event_type is LoanEventType.TERMIN and ev.event_type == LoanEventType.TERMIN.value:
                if ev.event_date == event_date:
                    raise LoanStateError(
                        f"det er allerede bokført en lånetermin for dette lånet per "
                        f"{event_date:%d.%m.%Y}. Reverser den eksisterende terminen først hvis "
                        "den må rettes, eller bruk ekstra avdrag"
                    )
                if (ev.event_date.year, ev.event_date.month) == (
                    event_date.year,
                    event_date.month,
                ):
                    raise LoanStateError(
                        f"det er allerede bokført en lånetermin for dette lånet i "
                        f"{event_date:%m.%Y} (per {ev.event_date:%d.%m.%Y}). Reverser den "
                        "eksisterende terminen først hvis den må rettes, bruk ekstra avdrag, "
                        "eller oppgi allow_duplicate=true hvis lånet har flere terminer i "
                        "samme måned"
                    )
            if (
                event_type is LoanEventType.EKSTRA_AVDRAG
                and ev.event_type == LoanEventType.EKSTRA_AVDRAG.value
                and ev.event_date == event_date
                and ev.principal_amount == principal
                and ev.interest_amount == interest
                and ev.fee_amount == fee
            ):
                raise LoanStateError(
                    f"det er allerede bokført et identisk ekstra avdrag på {total:.2f} kr for "
                    f"dette lånet per {event_date:%d.%m.%Y}. Reverser det eksisterende bilaget "
                    "først hvis det skal rettes"
                )

    _, _, _, _, _, remaining, _, _ = _loan_metrics(loan)
    if principal > remaining:
        raise LoanStateError(
            f"avdraget ({principal:.2f} kr) overstiger gjenværende hovedstol ({remaining:.2f} kr)"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, event_date.year, on=event_date
    )
    bank_acc = await _resolve_payment_account(db, company=company, payment_account=payment_account)
    liability_acc = await _resolve_liability_account_for_posting(
        db, company=company, account_number=loan.liability_account_number
    )
    chosen_interest_number = (
        interest_account_number.strip()
        if interest_account_number and interest_account_number.strip()
        else loan.interest_account_number
    )
    interest_acc = (
        await _resolve_interest_account_for_posting(
            db, company=company, account_number=chosen_interest_number
        )
        if interest > ZERO
        else None
    )
    fee_acc = (
        await _ensure_known_active_account(db, company=company, number=BANK_FEE_ACCOUNT)
        if fee > ZERO
        else None
    )
    party: Party | None = None
    if loan.party_id is not None:
        party = await db.scalar(
            select(Party).where(Party.id == loan.party_id, Party.company_id == company.id)
        )

    journal = await _laan_journal(db, company)
    default_prefix = "Ekstra avdrag" if event_type is LoanEventType.EKSTRA_AVDRAG else "Lånetermin"
    cleaned_desc = (description or "").strip()
    voucher_text = (cleaned_desc or f"{default_prefix}: {loan.name}")[:255]

    lines: list[TransactionLine] = []
    line_no = 1
    if principal > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(line_no),
                account=liability_acc,
                party=party,
                description=f"Avdrag: {loan.name}"[:255],
                debit=principal,
                credit=ZERO,
            )
        )
        line_no += 1
    if interest > ZERO and interest_acc is not None:
        lines.append(
            TransactionLine(
                record_id=str(line_no),
                account=interest_acc,
                description=f"Renter: {loan.name}"[:255],
                debit=interest,
                credit=ZERO,
            )
        )
        line_no += 1
    if fee > ZERO and fee_acc is not None:
        lines.append(
            TransactionLine(
                record_id=str(line_no),
                account=fee_acc,
                description=f"Termingebyr: {loan.name}"[:255],
                debit=fee,
                credit=ZERO,
            )
        )
        line_no += 1
    lines.append(
        TransactionLine(
            record_id=str(line_no),
            account=bank_acc,
            description=voucher_text,
            debit=ZERO,
            credit=total,
        )
    )

    voucher_type = (
        LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE
        if event_type is LoanEventType.EKSTRA_AVDRAG
        else LOAN_INSTALMENT_VOUCHER_TYPE
    )
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=event_date.month,
        transaction_date=event_date,
        gl_posting_date=event_date,
        description=voucher_text,
        voucher_type=voucher_type,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"{default_prefix} på lån «{loan.name}» ({loan.lender_name}): "
        f"avdrag {principal:.2f} kr, renter {interest:.2f} kr, gebyr {fee:.2f} kr, "
        f"totalt {total:.2f} kr.",
    )

    event = CompanyLoanEvent(
        company_id=company.id,
        loan_id=loan.id,
        event_type=event_type.value,
        event_date=event_date,
        principal_amount=principal,
        interest_amount=interest,
        fee_amount=fee,
        total_amount=total,
        settlement_mode=LoanInterestSettlement.BANK.value,
        interest_account_number=interest_acc.account_number if interest_acc is not None else None,
        transaction_pk=tx.id,
        created_by_user_id=booked_by_user_id,
    )
    db.add(event)
    loan.events.append(event)
    _sync_loan_status(loan)
    await db.flush()
    return loan, event, tx


async def book_interest(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    event_date: date,
    interest_amount: Decimal = ZERO,
    fee_amount: Decimal = ZERO,
    settlement_mode: LoanInterestSettlement = LoanInterestSettlement.BANK,
    interest_account_number: str | None = None,
    payment_account: str = BANK_ACCOUNT,
    description: str | None = None,
    booked_by_user_id: int | None = None,
) -> tuple[CompanyLoan, CompanyLoanEvent, Transaction]:
    """Post standalone loan interest and/or fees (paid from bank, capitalized, or accrued)."""
    company = await _lock_open_company(db, company)
    _reject_control_chars(description, multiline=True)
    _reject_control_chars(interest_account_number)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke bokføre renter eller gebyr")

    interest = _check_money(interest_amount, label="renter", allow_zero=True)
    fee = _check_money(fee_amount, label="gebyr", allow_zero=True)
    total = interest + fee
    if total <= ZERO:
        raise InvalidLoanDataError("summen av renter og gebyr må være større enn null")
    if total > schedule_engine.MAX_MONEY:
        raise InvalidLoanDataError("beløpet er for stort")
    if settlement_mode is LoanInterestSettlement.KAPITALISERT:
        _, principal_expanded, _, _, _, _, _, _ = _loan_metrics(loan)
        if loan.principal_amount + principal_expanded + total > schedule_engine.MAX_MONEY:
            raise InvalidLoanDataError("beløpet er for stort")
    if settlement_mode is LoanInterestSettlement.PAALOPT and fee > ZERO:
        raise InvalidLoanDataError(
            "påløpt rente mot konto 2960 kan ikke kombineres med gebyr. "
            "Før gebyret som betaling eller lagt til lånet"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, event_date.year, on=event_date
    )
    chosen_interest_number = (
        interest_account_number.strip()
        if interest_account_number and interest_account_number.strip()
        else loan.interest_account_number
    )
    interest_acc = (
        await _resolve_interest_account_for_posting(
            db, company=company, account_number=chosen_interest_number
        )
        if interest > ZERO
        else None
    )
    fee_acc = (
        await _ensure_known_active_account(db, company=company, number=BANK_FEE_ACCOUNT)
        if fee > ZERO
        else None
    )
    party: Party | None = None
    if loan.party_id is not None:
        party = await db.scalar(
            select(Party).where(Party.id == loan.party_id, Party.company_id == company.id)
        )

    credit_party: Party | None = None
    if settlement_mode is LoanInterestSettlement.BANK:
        credit_acc = await _resolve_payment_account(
            db, company=company, payment_account=payment_account
        )
        mode_label = f"betalt fra konto {credit_acc.account_number}"
        default_prefix = (
            "Renter og gebyr"
            if (interest > ZERO and fee > ZERO)
            else ("Renter" if interest > ZERO else "Lånegebyr")
        )
    elif settlement_mode is LoanInterestSettlement.KAPITALISERT:
        credit_acc = await _resolve_liability_account_for_posting(
            db, company=company, account_number=loan.liability_account_number
        )
        credit_party = party
        mode_label = f"lagt til lånet (konto {credit_acc.account_number})"
        default_prefix = "Kapitaliserte renter" if interest > ZERO else "Lånegebyr lagt til lån"
    else:
        credit_acc = await _ensure_known_active_account(
            db, company=company, number=ACCRUED_INTEREST_ACCOUNT
        )
        credit_party = party
        mode_label = f"påløpt mot konto {credit_acc.account_number}"
        default_prefix = "Påløpte renter"

    journal = await _laan_journal(db, company)
    cleaned_desc = (description or "").strip()
    voucher_text = (cleaned_desc or f"{default_prefix}: {loan.name}")[:255]

    lines: list[TransactionLine] = []
    line_no = 1
    if interest > ZERO and interest_acc is not None:
        lines.append(
            TransactionLine(
                record_id=str(line_no),
                account=interest_acc,
                description=f"Renter: {loan.name}"[:255],
                debit=interest,
                credit=ZERO,
            )
        )
        line_no += 1
    if fee > ZERO and fee_acc is not None:
        lines.append(
            TransactionLine(
                record_id=str(line_no),
                account=fee_acc,
                description=f"Gebyr: {loan.name}"[:255],
                debit=fee,
                credit=ZERO,
            )
        )
        line_no += 1
    lines.append(
        TransactionLine(
            record_id=str(line_no),
            account=credit_acc,
            party=credit_party,
            description=voucher_text,
            debit=ZERO,
            credit=total,
        )
    )

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=event_date.month,
        transaction_date=event_date,
        gl_posting_date=event_date,
        description=voucher_text,
        voucher_type=LOAN_INTEREST_VOUCHER_TYPE,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"{default_prefix} på lån «{loan.name}» ({loan.lender_name}): "
        f"renter {interest:.2f} kr, gebyr {fee:.2f} kr, totalt {total:.2f} kr ({mode_label}).",
    )

    event = CompanyLoanEvent(
        company_id=company.id,
        loan_id=loan.id,
        event_type=LoanEventType.RENTER.value,
        event_date=event_date,
        principal_amount=ZERO,
        interest_amount=interest,
        fee_amount=fee,
        total_amount=total,
        settlement_mode=settlement_mode.value,
        interest_account_number=interest_acc.account_number if interest_acc is not None else None,
        transaction_pk=tx.id,
        created_by_user_id=booked_by_user_id,
    )
    db.add(event)
    loan.events.append(event)
    _sync_loan_status(loan)
    await db.flush()
    return loan, event, tx


async def reverse_loan_event(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    loan_event_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[CompanyLoan, CompanyLoanEvent, Transaction]:
    # Lock Company -> CompanyLoan -> CompanyLoanEvent in canonical order and
    # resolve both IDs under company_id so sibling-company probes always return 404.
    company = await _lock_open_company(db, company)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    event = await get_loan_event_row(
        db, company=company, loan_event_id=loan_event_id, loan_id=loan.id, for_update=True
    )
    cleaned = _check_explanation(explanation)
    if event.transaction_pk is None or event.reversal_transaction_pk is not None:
        raise LoanStateError("lånehendelsen er allerede reversert eller har ikke noe bilag")

    # Never allow reversing the initial drawdown while any other unreversed loan
    # event (repayment, expansion, or interest) stands on the loan, which would
    # push GL liability 2220 into a negative/debit balance.
    if event.event_type == LoanEventType.UTBETALING.value:
        dependent_event_id = await db.scalar(
            select(CompanyLoanEvent.id)
            .where(
                CompanyLoanEvent.company_id == company.id,
                CompanyLoanEvent.loan_id == loan.id,
                CompanyLoanEvent.id != event.id,
                CompanyLoanEvent.reversal_transaction_pk.is_(None),
                CompanyLoanEvent.event_type.in_(
                    (
                        LoanEventType.TERMIN.value,
                        LoanEventType.EKSTRA_AVDRAG.value,
                        LoanEventType.UTVIDELSE.value,
                        LoanEventType.RENTER.value,
                    )
                ),
            )
            .limit(1)
        )
        if dependent_event_id is not None:
            raise LoanStateError(
                "kan ikke reversere utbetalingen så lenge det finnes aktive avdrag, "
                "utvidelser eller renteføringer på lånet. Reverser disse først"
            )

    # Never allow reversing an expansion or capitalized interest event if active
    # repayments already rely on that principal, which would leave remaining
    # principal out of sync with the general ledger.
    if (
        event.event_type == LoanEventType.UTVIDELSE.value
        or event.settlement_mode == LoanInterestSettlement.KAPITALISERT.value
    ):
        reduction = (
            event.principal_amount
            if event.event_type == LoanEventType.UTVIDELSE.value
            else (event.interest_amount + event.fee_amount)
        )
        _, principal_expanded, principal_repaid, _, _, _, _, _ = _loan_metrics(loan)
        if loan.principal_amount + principal_expanded - reduction < principal_repaid:
            raise LoanStateError(
                "kan ikke reversere utvidelsen eller kapitaliserte renter før avdrag som "
                "dekker beløpet er reversert"
            )

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=event.transaction_pk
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
        description=f"Reversering av {original.transaction_id}: {original.description}"[:255],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = reversed_by_user_id
    posting.post(reversal)
    db.add(reversal)
    try:
        await db.flush()
    except IntegrityError as error:
        raise LoanStateError(
            "lånehendelsen er allerede reversert eller har ikke noe bilag"
        ) from error
    await _write_explanation(db, company, reversal, cleaned)

    event.reversal_transaction_pk = reversal.id
    if (
        event.event_type == LoanEventType.UTBETALING.value
        and loan.drawdown_transaction_pk == event.transaction_pk
    ):
        loan.drawdown_transaction_pk = None
    _sync_loan_status(loan)
    await db.flush()
    return loan, event, reversal
