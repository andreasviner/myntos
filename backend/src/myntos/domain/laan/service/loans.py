"""Loan metrics, view hydration, lookups, queries, and CRUD/deletion."""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.laan import schedule as schedule_engine
from myntos.domain.laan.errors import (
    InvalidLoanDataError,
    LoanEventNotFoundError,
    LoanNotFoundError,
    LoanStateError,
)
from myntos.domain.laan.models import (
    CompanyLoan,
    CompanyLoanEvent,
    LoanEventType,
    LoanInterestSettlement,
    LoanStatus,
    LoanType,
    RepaymentType,
)
from myntos.domain.ledger import parties, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import INTEREST_EXPENSE_ACCOUNT, LAAN_JOURNAL_ID
from myntos.domain.ledger.errors import PartyNotFoundError
from myntos.domain.ledger.lookups import (
    user_names_by_id as _user_names,
)
from myntos.domain.ledger.lookups import (
    voucher_numbers_by_id as _voucher_numbers,
)
from myntos.domain.ledger.lookups import (
    write_voucher_explanation as _write_explanation,
)
from myntos.domain.ledger.models import Company, Party, Transaction

from ._common import (
    DEFAULT_LIABILITY_ACCOUNT,
    MAX_NAME,
    MAX_NOTES,
    ZERO,
    LoanCreateInput,
    LoanEventView,
    LoanPatchInput,
    LoanUpdateInput,
    LoanView,
    _check_explanation,
    _check_money,
    _is_valid_pg_int32,
    _lock_open_company,
    _party_names,
    _reject_control_chars,
    _validate_interest_account,
    _validate_liability_account,
)


def _loan_metrics(
    loan: CompanyLoan,
) -> tuple[bool, Decimal, Decimal, Decimal, Decimal, Decimal, int, date | None]:
    active = [ev for ev in loan.events if ev.reversal_transaction_pk is None]
    drawdown_booked = loan.drawdown_transaction_pk is not None or any(
        ev.event_type == LoanEventType.UTBETALING.value for ev in active
    )
    expansions = sum(
        (ev.principal_amount for ev in active if ev.event_type == LoanEventType.UTVIDELSE.value),
        ZERO,
    )
    capitalized = sum(
        (
            ev.interest_amount + ev.fee_amount
            for ev in active
            if ev.settlement_mode == LoanInterestSettlement.KAPITALISERT.value
        ),
        ZERO,
    )
    principal_expanded = expansions + capitalized
    repayments = [
        ev
        for ev in active
        if ev.event_type in (LoanEventType.TERMIN.value, LoanEventType.EKSTRA_AVDRAG.value)
    ]
    interest_events = [
        ev
        for ev in active
        if ev.event_type
        in (
            LoanEventType.TERMIN.value,
            LoanEventType.EKSTRA_AVDRAG.value,
            LoanEventType.RENTER.value,
        )
    ]
    principal_repaid = sum((ev.principal_amount for ev in repayments), ZERO)
    interest_paid = sum((ev.interest_amount for ev in interest_events), ZERO)
    fees_paid = sum((ev.fee_amount for ev in interest_events), ZERO)
    remaining_principal = max(ZERO, loan.principal_amount + principal_expanded - principal_repaid)
    posted_termin_count = sum(1 for ev in active if ev.event_type == LoanEventType.TERMIN.value)
    last_event_date = max((ev.event_date for ev in repayments), default=None)
    return (
        drawdown_booked,
        principal_expanded,
        principal_repaid,
        interest_paid,
        fees_paid,
        remaining_principal,
        posted_termin_count,
        last_event_date,
    )


def _sync_loan_status(loan: CompanyLoan) -> None:
    if loan.status == LoanStatus.AVSLUTTET.value:
        return
    _, _, principal_repaid, _, _, remaining, _, _ = _loan_metrics(loan)
    # A flexible loan registered at 0,00 kr starts active so the owner can expand
    # it whenever liquidity is injected; once debt has actually been repaid down
    # to 0,00 kr, status moves to nedbetalt (and back to aktiv if expanded again).
    if remaining == ZERO and principal_repaid > ZERO:
        loan.status = LoanStatus.NEDBETALT.value
    else:
        loan.status = LoanStatus.AKTIV.value


def _build_loan_view(
    loan: CompanyLoan,
    *,
    voucher_nos: dict[int, str],
    user_names: dict[int, str],
    party_names: dict[int, str],
) -> LoanView:
    (
        drawdown_booked,
        principal_expanded,
        principal_repaid,
        interest_paid,
        fees_paid,
        remaining_principal,
        posted_termin_count,
        last_event_date,
    ) = _loan_metrics(loan)
    repayment_type = RepaymentType(loan.repayment_type)
    if (
        repayment_type is RepaymentType.FLEKSIBELT
        or loan.term_months is None
        or loan.first_payment_date is None
    ):
        suggestion = None
    else:
        plan = schedule_engine.build_schedule(
            principal_amount=loan.principal_amount,
            annual_interest_rate=loan.annual_interest_rate,
            term_months=loan.term_months,
            repayment_type=repayment_type,
            first_payment_date=loan.first_payment_date,
            monthly_fee=loan.monthly_fee,
        )
        suggestion = (
            None
            if loan.status == LoanStatus.AVSLUTTET.value
            else schedule_engine.next_due_instalment(
                plan,
                remaining_principal=remaining_principal,
                posted_termin_count=posted_termin_count,
                last_event_date=last_event_date,
            )
        )
    event_views = [
        LoanEventView(
            id=ev.id,
            loan_id=ev.loan_id,
            event_type=LoanEventType(ev.event_type),
            event_date=ev.event_date,
            principal_amount=ev.principal_amount,
            interest_amount=ev.interest_amount,
            fee_amount=ev.fee_amount,
            total_amount=ev.total_amount,
            settlement_mode=LoanInterestSettlement(ev.settlement_mode),
            interest_account_number=ev.interest_account_number,
            transaction_id=ev.transaction_pk,
            voucher_no=(
                voucher_nos.get(ev.transaction_pk) if ev.transaction_pk is not None else None
            ),
            reversal_transaction_id=ev.reversal_transaction_pk,
            reversal_voucher_no=(
                voucher_nos.get(ev.reversal_transaction_pk)
                if ev.reversal_transaction_pk is not None
                else None
            ),
            reversed=ev.reversal_transaction_pk is not None,
            created_by_id=ev.created_by_user_id,
            created_by_name=(
                user_names.get(ev.created_by_user_id) if ev.created_by_user_id is not None else None
            ),
            created_at=ev.created_at,
        )
        for ev in loan.events
    ]
    return LoanView(
        id=loan.id,
        company_id=loan.company_id,
        journal=LAAN_JOURNAL_ID,
        name=loan.name,
        lender_name=loan.lender_name,
        party_id=loan.party_id,
        party_name=party_names.get(loan.party_id) if loan.party_id is not None else None,
        loan_type=LoanType(loan.loan_type),
        liability_account_number=loan.liability_account_number,
        interest_account_number=loan.interest_account_number,
        principal_amount=loan.principal_amount,
        annual_interest_rate=loan.annual_interest_rate,
        term_months=loan.term_months,
        repayment_type=repayment_type,
        start_date=loan.start_date,
        first_payment_date=loan.first_payment_date,
        monthly_fee=loan.monthly_fee,
        status=LoanStatus(loan.status),
        notes=loan.notes,
        drawdown_transaction_id=loan.drawdown_transaction_pk,
        drawdown_voucher_no=(
            voucher_nos.get(loan.drawdown_transaction_pk)
            if loan.drawdown_transaction_pk is not None
            else None
        ),
        drawdown_booked=drawdown_booked,
        principal_expanded=principal_expanded,
        principal_repaid=principal_repaid,
        interest_paid=interest_paid,
        fees_paid=fees_paid,
        remaining_principal=remaining_principal,
        posted_termin_count=posted_termin_count,
        next_instalment=suggestion,
        created_by_id=loan.created_by_user_id,
        created_by_name=(
            user_names.get(loan.created_by_user_id) if loan.created_by_user_id is not None else None
        ),
        created_at=loan.created_at,
        events=event_views,
    )


# --- Loan lookup helpers (used by API and approval_targets) ----------------------


async def get_loan_row(
    db: AsyncSession, *, company: Company, loan_id: int, for_update: bool = False
) -> CompanyLoan:
    if not _is_valid_pg_int32(loan_id):
        raise LoanNotFoundError("finner ikke lånet i dette regnskapet")
    stmt = (
        select(CompanyLoan)
        .options(selectinload(CompanyLoan.events))
        .execution_options(populate_existing=True)
        .where(CompanyLoan.id == loan_id, CompanyLoan.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    loan = await db.scalar(stmt)
    if loan is None:
        raise LoanNotFoundError("finner ikke lånet i dette regnskapet")
    return loan


async def get_loan_event_row(
    db: AsyncSession,
    *,
    company: Company,
    loan_event_id: int,
    loan_id: int | None = None,
    for_update: bool = False,
) -> CompanyLoanEvent:
    if not _is_valid_pg_int32(loan_event_id) or (
        loan_id is not None and not _is_valid_pg_int32(loan_id)
    ):
        raise LoanEventNotFoundError("finner ikke lånehendelsen i dette regnskapet")
    query = select(CompanyLoanEvent).where(
        CompanyLoanEvent.id == loan_event_id,
        CompanyLoanEvent.company_id == company.id,
    )
    if loan_id is not None:
        query = query.where(CompanyLoanEvent.loan_id == loan_id)
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    event = await db.scalar(query)
    if event is None:
        raise LoanEventNotFoundError("finner ikke lånehendelsen i dette regnskapet")
    return event


# --- Loan service operations -----------------------------------------------------


async def list_loans(db: AsyncSession, *, company: Company) -> list[LoanView]:
    loans = list(
        await db.scalars(
            select(CompanyLoan)
            .options(selectinload(CompanyLoan.events))
            .where(CompanyLoan.company_id == company.id)
            .order_by(CompanyLoan.start_date.desc(), CompanyLoan.id.desc())
        )
    )
    tx_ids: set[int] = set()
    user_ids: set[int] = set()
    party_ids: set[int] = set()
    for loan in loans:
        if loan.drawdown_transaction_pk is not None:
            tx_ids.add(loan.drawdown_transaction_pk)
        if loan.created_by_user_id is not None:
            user_ids.add(loan.created_by_user_id)
        if loan.party_id is not None:
            party_ids.add(loan.party_id)
        for ev in loan.events:
            if ev.transaction_pk is not None:
                tx_ids.add(ev.transaction_pk)
            if ev.reversal_transaction_pk is not None:
                tx_ids.add(ev.reversal_transaction_pk)
            if ev.created_by_user_id is not None:
                user_ids.add(ev.created_by_user_id)
    voucher_nos = await _voucher_numbers(db, company, tx_ids)
    user_names = await _user_names(db, user_ids)
    party_names = await _party_names(db, company=company, party_ids=party_ids)
    return [
        _build_loan_view(
            loan, voucher_nos=voucher_nos, user_names=user_names, party_names=party_names
        )
        for loan in loans
    ]


async def get_loan(db: AsyncSession, *, company: Company, loan_id: int) -> LoanView:
    loan = await get_loan_row(db, company=company, loan_id=loan_id)
    tx_ids: set[int] = set()
    user_ids: set[int] = set()
    party_ids: set[int] = set()
    if loan.drawdown_transaction_pk is not None:
        tx_ids.add(loan.drawdown_transaction_pk)
    if loan.created_by_user_id is not None:
        user_ids.add(loan.created_by_user_id)
    if loan.party_id is not None:
        party_ids.add(loan.party_id)
    for ev in loan.events:
        if ev.transaction_pk is not None:
            tx_ids.add(ev.transaction_pk)
        if ev.reversal_transaction_pk is not None:
            tx_ids.add(ev.reversal_transaction_pk)
        if ev.created_by_user_id is not None:
            user_ids.add(ev.created_by_user_id)
    voucher_nos = await _voucher_numbers(db, company, tx_ids)
    user_names = await _user_names(db, user_ids)
    party_names = await _party_names(db, company=company, party_ids=party_ids)
    return _build_loan_view(
        loan, voucher_nos=voucher_nos, user_names=user_names, party_names=party_names
    )


async def get_loan_schedule(
    db: AsyncSession, *, company: Company, loan_id: int
) -> tuple[LoanView, schedule_engine.LoanSchedule]:
    view = await get_loan(db, company=company, loan_id=loan_id)
    if (
        view.repayment_type is RepaymentType.FLEKSIBELT
        or view.term_months is None
        or view.first_payment_date is None
    ):
        raise LoanStateError("fleksible lån har ingen fast nedbetalingsplan")
    plan = schedule_engine.build_schedule(
        principal_amount=view.principal_amount,
        annual_interest_rate=view.annual_interest_rate,
        term_months=view.term_months,
        repayment_type=view.repayment_type,
        first_payment_date=view.first_payment_date,
        monthly_fee=view.monthly_fee,
    )
    return view, plan


def _validate_loan_terms(
    *,
    repayment_type: RepaymentType,
    principal_amount: Decimal,
    annual_interest_rate: Decimal,
    term_months: int | None,
    start_date: date,
    first_payment_date: date | None,
    monthly_fee: Decimal,
) -> tuple[Decimal, Decimal, int | None, date | None, Decimal]:
    """Validate and normalize schedule or flexible loan contract terms."""
    if repayment_type is RepaymentType.FLEKSIBELT:
        principal = _check_money(principal_amount, label="hovedstol", allow_zero=True)
        rate = schedule_engine.check_rate(annual_interest_rate)
        fee = _check_money(monthly_fee, label="termingebyr", allow_zero=True)
        return principal, rate, None, None, fee

    if term_months is None:
        raise InvalidLoanDataError("løpetid (måneder) må oppgis for lån med nedbetalingsplan")
    if first_payment_date is None:
        raise InvalidLoanDataError("første forfallsdato må oppgis for lån med nedbetalingsplan")
    if first_payment_date < start_date:
        raise InvalidLoanDataError("første forfallsdato kan ikke være før startdatoen")
    plan = schedule_engine.build_schedule(
        principal_amount=principal_amount,
        annual_interest_rate=annual_interest_rate,
        term_months=term_months,
        repayment_type=repayment_type,
        first_payment_date=first_payment_date,
        monthly_fee=monthly_fee,
    )
    return (
        plan.principal_amount,
        plan.annual_interest_rate,
        plan.term_months,
        first_payment_date,
        plan.monthly_fee,
    )


async def create_loan(
    db: AsyncSession,
    *,
    company: Company,
    data: LoanCreateInput,
    created_by_user_id: int | None,
) -> CompanyLoan:
    company = await _lock_open_company(db, company)
    _reject_control_chars(data.name)
    _reject_control_chars(data.lender_name)
    _reject_control_chars(data.notes, multiline=True)
    name = data.name.strip()
    if not name or len(name) > MAX_NAME:
        raise InvalidLoanDataError(f"lånenavnet må være mellom 1 og {MAX_NAME} tegn")
    lender_name = data.lender_name.strip()
    if not lender_name or len(lender_name) > MAX_NAME:
        raise InvalidLoanDataError(f"långiver må være mellom 1 og {MAX_NAME} tegn")
    notes = (data.notes or "").strip() or None
    if notes is not None and len(notes) > MAX_NOTES:
        raise InvalidLoanDataError(f"notatet kan være høyst {MAX_NOTES} tegn")

    principal, rate, term_months, first_payment_date, monthly_fee = _validate_loan_terms(
        repayment_type=data.repayment_type,
        principal_amount=data.principal_amount,
        annual_interest_rate=data.annual_interest_rate,
        term_months=data.term_months,
        start_date=data.start_date,
        first_payment_date=data.first_payment_date,
        monthly_fee=data.monthly_fee,
    )

    liability_number = (
        data.liability_account_number.strip()
        if data.liability_account_number and data.liability_account_number.strip()
        else DEFAULT_LIABILITY_ACCOUNT[data.loan_type]
    )
    liability_number = await _validate_liability_account(
        db, company=company, account_number=liability_number
    )
    interest_number = (
        data.interest_account_number.strip()
        if data.interest_account_number and data.interest_account_number.strip()
        else INTEREST_EXPENSE_ACCOUNT
    )
    interest_number = await _validate_interest_account(
        db, company=company, account_number=interest_number
    )

    party: Party | None = None
    if data.party_id is not None:
        if not _is_valid_pg_int32(data.party_id):
            raise PartyNotFoundError("finner ikke motparten")
        party = await parties.get_party(db, company=company, party_pk=data.party_id)

    loan = CompanyLoan(
        company_id=company.id,
        name=name,
        lender_name=lender_name,
        party_id=party.id if party is not None else None,
        loan_type=data.loan_type.value,
        liability_account_number=liability_number,
        interest_account_number=interest_number,
        principal_amount=principal,
        annual_interest_rate=rate,
        term_months=term_months,
        repayment_type=data.repayment_type.value,
        start_date=data.start_date,
        first_payment_date=first_payment_date,
        monthly_fee=monthly_fee,
        status=LoanStatus.AKTIV.value,
        notes=notes,
        created_by_user_id=created_by_user_id,
    )
    db.add(loan)
    await db.flush()
    return loan


def _merge_loan_patch(
    existing: CompanyLoan, patch: LoanPatchInput, fields_set: AbstractSet[str]
) -> LoanUpdateInput:
    """Merge a partial PATCH onto the locked ``existing`` loan row."""
    return LoanUpdateInput(
        name=patch.name if "name" in fields_set and patch.name is not None else existing.name,
        lender_name=(
            patch.lender_name
            if "lender_name" in fields_set and patch.lender_name is not None
            else existing.lender_name
        ),
        loan_type=(
            patch.loan_type
            if "loan_type" in fields_set and patch.loan_type is not None
            else LoanType(existing.loan_type)
        ),
        liability_account_number=(
            patch.liability_account_number
            if "liability_account_number" in fields_set
            and patch.liability_account_number is not None
            else existing.liability_account_number
        ),
        interest_account_number=(
            patch.interest_account_number
            if "interest_account_number" in fields_set and patch.interest_account_number is not None
            else existing.interest_account_number
        ),
        party_id=patch.party_id if "party_id" in fields_set else existing.party_id,
        principal_amount=(
            patch.principal_amount
            if "principal_amount" in fields_set and patch.principal_amount is not None
            else existing.principal_amount
        ),
        annual_interest_rate=(
            patch.annual_interest_rate
            if "annual_interest_rate" in fields_set and patch.annual_interest_rate is not None
            else existing.annual_interest_rate
        ),
        term_months=patch.term_months if "term_months" in fields_set else existing.term_months,
        repayment_type=(
            patch.repayment_type
            if "repayment_type" in fields_set and patch.repayment_type is not None
            else RepaymentType(existing.repayment_type)
        ),
        start_date=(
            patch.start_date
            if "start_date" in fields_set and patch.start_date is not None
            else existing.start_date
        ),
        first_payment_date=(
            patch.first_payment_date
            if "first_payment_date" in fields_set
            else existing.first_payment_date
        ),
        monthly_fee=(
            patch.monthly_fee
            if "monthly_fee" in fields_set and patch.monthly_fee is not None
            else existing.monthly_fee
        ),
        notes=patch.notes if "notes" in fields_set else existing.notes,
    )


async def update_loan(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    data: LoanUpdateInput | None = None,
    patch: LoanPatchInput | None = None,
    fields_set: AbstractSet[str] | None = None,
) -> CompanyLoan:
    """Update contract parameters on an existing loan without altering posted vouchers.

    Posted ``LAAN`` vouchers stay immutable under bokføringsloven. Forward-looking
    schedule parameters (dates, interest rate, interest account, term length,
    repayment method, fee, name, lender, party, notes) can always be corrected;
    liability account and initial principal are locked once active booked events
    depend on them.
    """
    if (data is None) == (patch is None):
        raise ValueError("pass either data or patch to update_loan")
    company = await _lock_open_company(db, company)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke endres")

    effective = (
        data
        if data is not None
        else _merge_loan_patch(
            loan,
            patch,  # type: ignore[arg-type]
            fields_set if fields_set is not None else frozenset(),
        )
    )
    _reject_control_chars(effective.name)
    _reject_control_chars(effective.lender_name)
    _reject_control_chars(effective.notes, multiline=True)
    name = effective.name.strip()
    if not name or len(name) > MAX_NAME:
        raise InvalidLoanDataError(f"lånenavnet må være mellom 1 og {MAX_NAME} tegn")
    lender_name = effective.lender_name.strip()
    if not lender_name or len(lender_name) > MAX_NAME:
        raise InvalidLoanDataError(f"långiver må være mellom 1 og {MAX_NAME} tegn")
    notes = (effective.notes or "").strip() or None
    if notes is not None and len(notes) > MAX_NOTES:
        raise InvalidLoanDataError(f"notatet kan være høyst {MAX_NOTES} tegn")

    principal, rate, term_months, first_payment_date, monthly_fee = _validate_loan_terms(
        repayment_type=effective.repayment_type,
        principal_amount=effective.principal_amount,
        annual_interest_rate=effective.annual_interest_rate,
        term_months=effective.term_months,
        start_date=effective.start_date,
        first_payment_date=effective.first_payment_date,
        monthly_fee=effective.monthly_fee,
    )

    active_events = [ev for ev in loan.events if ev.reversal_transaction_pk is None]
    has_active_events = bool(active_events) or loan.drawdown_transaction_pk is not None
    drawdown_booked, principal_expanded, principal_repaid, _, _, _, _, _ = _loan_metrics(loan)

    liability_number = effective.liability_account_number.strip()
    if liability_number != loan.liability_account_number:
        if has_active_events:
            raise LoanStateError(
                "kan ikke endre gjeldskonto når lånet har aktive bokførte hendelser"
            )
        liability_number = await _validate_liability_account(
            db, company=company, account_number=liability_number
        )

    interest_number = await _validate_interest_account(
        db, company=company, account_number=effective.interest_account_number
    )

    if principal != loan.principal_amount:
        if drawdown_booked:
            raise LoanStateError(
                "kan ikke endre hovedstol når utbetalingen er bokført. Reverser utbetalingen først"
            )
        if principal + principal_expanded < principal_repaid:
            raise LoanStateError(
                f"hovedstolen ({principal:.2f} kr) kan ikke være lavere enn "
                f"allerede nedbetalt avdrag ({principal_repaid:.2f} kr)"
            )

    party: Party | None = None
    if effective.party_id is not None:
        if not _is_valid_pg_int32(effective.party_id):
            raise PartyNotFoundError("finner ikke motparten")
        party = await parties.get_party(db, company=company, party_pk=effective.party_id)

    loan.name = name
    loan.lender_name = lender_name
    loan.party_id = party.id if party is not None else None
    loan.loan_type = effective.loan_type.value
    loan.liability_account_number = liability_number
    loan.interest_account_number = interest_number
    loan.principal_amount = principal
    loan.annual_interest_rate = rate
    loan.term_months = term_months
    loan.repayment_type = effective.repayment_type.value
    loan.start_date = effective.start_date
    loan.first_payment_date = first_payment_date
    loan.monthly_fee = monthly_fee
    loan.notes = notes
    _sync_loan_status(loan)
    await db.flush()
    return loan


async def delete_loan(db: AsyncSession, *, company: Company, loan_id: int) -> None:
    """Delete a loan that has no active (unreversed) booked events.

    A loan with only reversed events may be removed safely: every original
    ``LAAN`` voucher, its linked mirror reversal, and both ``VoucherExplanation``
    rows remain permanently in ``gl_transaction`` (bokføringsloven § 9 / § 13),
    and attached agreements remain in Dokumentarkiv (``ON DELETE SET NULL``).
    Active (unreversed) events still refuse here so no active ``LAAN`` voucher
    can be orphaned without a reversal path; use :func:`reverse_and_delete_loan`
    to reverse them atomically before removing the loan.
    """
    company = await _lock_open_company(db, company)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    active_events = [ev for ev in loan.events if ev.reversal_transaction_pk is None]
    if active_events or loan.drawdown_transaction_pk is not None:
        raise LoanStateError(
            "kan ikke slette et lån som har aktive bokførte hendelser. "
            "Reverser hendelsene først, eller slett lånet med reversering og begrunnelse"
        )
    await db.delete(loan)
    await db.flush()


async def reverse_and_delete_loan(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[int, str, list[Transaction]]:
    """Atomically reverse every active booked event on a loan and delete the loan card.

    All target financial years and monthly period locks are checked before any
    reversal voucher is created, so a closed year or locked month refuses
    cleanly without partial reversals or removing the loan. Every original
    voucher and its mirror reversal remain immutable in the ``LAAN`` journal
    with the supplied written explanation (bokføringsforskriften § 5-12).
    """
    company = await _lock_open_company(db, company)
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    cleaned = _check_explanation(explanation)

    active_tx_pks: list[int] = []
    seen_pks: set[int] = set()
    for ev in loan.events:
        if (
            ev.reversal_transaction_pk is None
            and ev.transaction_pk is not None
            and ev.transaction_pk not in seen_pks
        ):
            seen_pks.add(ev.transaction_pk)
            active_tx_pks.append(ev.transaction_pk)
    if loan.drawdown_transaction_pk is not None and loan.drawdown_transaction_pk not in seen_pks:
        seen_pks.add(loan.drawdown_transaction_pk)
        active_tx_pks.insert(0, loan.drawdown_transaction_pk)

    if not active_tx_pks:
        raise LoanStateError(
            "lånet har ingen aktive bokførte hendelser å reversere. Slett lånet direkte i stedet"
        )

    # Validate every original voucher, reversal state, financial year, and
    # period lock upfront in canonical ascending year order so multi-year loans
    # cannot deadlock with concurrent year-end closing and remain all-or-nothing.
    originals: list[Transaction] = []
    for tx_pk in active_tx_pks:
        original = await ledger_service.get_voucher(db, company=company, voucher_pk=tx_pk)
        already = await db.scalar(
            select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
        )
        if already is not None:
            raise LoanStateError("lånehendelsen er allerede reversert eller har ikke noe bilag")
        originals.append(original)

    fy_years: dict[int, int] = {}
    for orig in sorted(originals, key=lambda t: (t.financial_year, t.gl_posting_date, t.id)):
        financial_year = await ledger_service.ensure_financial_year(
            db, company, orig.financial_year, on=orig.gl_posting_date
        )
        fy_years[orig.id] = financial_year.year

    reversals: list[Transaction] = []
    deleted_id = loan.id
    deleted_name = loan.name
    async with db.begin_nested():
        for original in originals:
            fy_year = fy_years[original.id]
            reversal = posting.build_reversal(
                original,
                transaction_id=await ledger_service._next_voucher_number(
                    db, original.journal_id, fy_year
                ),
                gl_posting_date=original.gl_posting_date,
                period=original.period,
                financial_year=fy_year,
                description=f"Reversering av {original.transaction_id}: {original.description}"[
                    :255
                ],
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
            reversals.append(reversal)

        await db.delete(loan)
        await db.flush()
    return deleted_id, deleted_name, reversals
