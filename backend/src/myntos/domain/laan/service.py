"""Domain service for company loans, repayments, and AS dividends.

Nothing here commits; the HTTP request owns the database transaction so every
event record, voucher, and written explanation persists atomically.

**Accounting rules:**

- Loans are posted in the dedicated ``LAAN`` journal with zero VAT (loan
  drawdowns, expansions, principal repayments, interest, and bank fees are
  outside VAT per merverdiavgiftsloven § 3-6):
  - Drawdown / expansion: ``Dr 1920 Bankinnskudd`` / ``Cr liability_account``
    (e.g. ``2220``, ``2240``, ``2255``, ``2290``, ``2380``, ``2915``).
  - Instalment / extra repayment: ``Dr liability_account`` (principal) +
    ``Dr interest_account`` (default ``8150``, configurable e.g. ``8159``,
    ``8130``) + ``Dr 7770 Bank- og kortgebyr`` (fee) / ``Cr 1920 Bankinnskudd``
    (total).
  - Standalone interest / fee: ``Dr interest_account`` + ``Dr 7770`` /
    ``Cr 1920`` (bank), ``Cr liability_account`` (capitalized onto the loan,
    increasing remaining principal), or ``Cr 2960 Påløpte renter`` (accrued
    unpaid interest, fee must be zero).
- AS dividends (``utbytte``) are refused for sole proprietors (ENK), which use
  private drawings on ``2060 Privatkonto`` instead:
  - Provision: ``Dr 8920 Avsatt utbytte`` / ``Cr 2800 Avsatt utbytte``.
  - Payout (full or partial, capped at remaining unpaid amount):
    ``Dr 2800 Avsatt utbytte`` / ``Cr 1920 Bankinnskudd``.
- Corrections are immutable reversals via :func:`myntos.domain.ledger.posting.build_reversal`
  carrying a mandatory written reason (>= 10 characters, bokføringsforskriften
  § 5-12). Every posting and reversal runs through
  :func:`myntos.domain.ledger.service.ensure_financial_year` with ``on=`` so
  closed financial years and monthly period locks are strictly enforced.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.laan import schedule as schedule_engine
from myntos.domain.laan.errors import (
    DividendNotFoundError,
    DividendPayoutNotFoundError,
    DividendStateError,
    InvalidLoanDataError,
    LoanEventNotFoundError,
    LoanNotFoundError,
    LoanStateError,
)
from myntos.domain.laan.models import (
    CompanyLoan,
    CompanyLoanEvent,
    DividendDecision,
    DividendKind,
    DividendPayout,
    DividendStatus,
    LoanEventType,
    LoanInterestSettlement,
    LoanStatus,
    LoanType,
    RepaymentType,
)
from myntos.domain.ledger import kontoplan, parties, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    ACCRUED_INTEREST_ACCOUNT,
    AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    BANK_ACCOUNT,
    BANK_FEE_ACCOUNT,
    BANK_LOAN_ACCOUNT,
    CASH_ACCOUNT,
    CUSTOMER_ADVANCE_ACCOUNT,
    DIVIDEND_DISPOSITION_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    DIVIDEND_PAYOUT_VOUCHER_TYPE,
    DIVIDEND_PROVISION_VOUCHER_TYPE,
    EMPLOYEE_PAYABLES_ACCOUNT,
    GROUP_INTEREST_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    INTEREST_EXPENSE_ACCOUNT,
    LAAN_ACCOUNTS_BY_NUMBER,
    LAAN_JOURNAL_DESCRIPTION,
    LAAN_JOURNAL_ID,
    LAAN_JOURNAL_TYPE,
    LOAN_DRAWDOWN_VOUCHER_TYPE,
    LOAN_EXPANSION_VOUCHER_TYPE,
    LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE,
    LOAN_INSTALMENT_VOUCHER_TYPE,
    LOAN_INTEREST_VOUCHER_TYPE,
    OTHER_INTEREST_EXPENSE_ACCOUNT,
    OTHER_LONG_TERM_LOAN_ACCOUNT,
    OTP_PAYABLE_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    SHAREHOLDER_LOAN_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.errors import AccountNotFoundError, InactiveAccountError
from myntos.domain.ledger.lookups import (
    MAX_EXPLANATION as MAX_EXPLANATION,
)
from myntos.domain.ledger.lookups import (
    user_names_by_id as _user_names,
)
from myntos.domain.ledger.lookups import (
    voucher_numbers_by_id as _voucher_numbers,
)
from myntos.domain.ledger.lookups import (
    write_voucher_explanation as _write_explanation,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Party,
    Transaction,
    TransactionLine,
)

ZERO = Decimal("0.00")
ORE = Decimal("0.01")

MAX_NAME = 200
MAX_NOTES = 1000
MIN_EXPLANATION = 10

DEFAULT_LIABILITY_ACCOUNT: dict[LoanType, str] = {
    LoanType.BANKLAN: BANK_LOAN_ACCOUNT,
    LoanType.AKSJONAERLAN: SHAREHOLDER_LOAN_ACCOUNT,
    LoanType.ANNET: OTHER_LONG_TERM_LOAN_ACCOUNT,
}

# Accounts that belong to statutory subledgers, taxes, payroll, or dividends
# and must never be used as a loan liability account.
_FORBIDDEN_LOAN_ACCOUNTS: frozenset[str] = frozenset(
    {
        RECEIVABLES_ACCOUNT,
        PAYABLES_ACCOUNT,
        "2500",
        WITHHOLDING_TAX_ACCOUNT,
        OUTPUT_VAT_ACCOUNT,
        INPUT_VAT_ACCOUNT,
        VAT_SETTLEMENT_ACCOUNT,
        AGA_PAYABLE_ACCOUNT,
        AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
        DIVIDEND_PAYABLE_ACCOUNT,
        CUSTOMER_ADVANCE_ACCOUNT,
        EMPLOYEE_PAYABLES_ACCOUNT,
        SALARY_PAYABLE_ACCOUNT,
        HOLIDAY_PAY_PAYABLE_ACCOUNT,
        OTP_PAYABLE_ACCOUNT,
        ACCRUED_INTEREST_ACCOUNT,
        "2970",
    }
)

# Interest expense accounts auto-created on demand when chosen on a loan or
# booking (8150 is already in STANDARD_ACCOUNTS; 8130 and 8159 are in LAAN_ACCOUNTS).
_KNOWN_INTEREST_ACCOUNTS: frozenset[str] = frozenset(
    {
        INTEREST_EXPENSE_ACCOUNT,
        GROUP_INTEREST_EXPENSE_ACCOUNT,
        OTHER_INTEREST_EXPENSE_ACCOUNT,
    }
)

# Organisation forms that may legally distribute AS-style dividends over 8920/2800.
_DIVIDEND_ALLOWED_FORMS: frozenset[str] = frozenset({"AS", "ASA", "NUF"})


def is_enk(company: Company) -> bool:
    """Whether ``company`` is registered as a sole proprietorship (ENK)."""
    return (company.organisation_form or "").strip().upper() == "ENK"


def _require_as_for_dividend(company: Company) -> None:
    form = (company.organisation_form or "").strip().upper()
    if form == "ENK":
        raise InvalidLoanDataError(
            "Enkeltpersonforetak (ENK) kan ikke dele ut utbytte. "
            "Bruk privatuttak på konto 2060 Privatkonto i stedet."
        )
    if form and form not in _DIVIDEND_ALLOWED_FORMS:
        raise InvalidLoanDataError(
            f"Utbytte over konto 8920 og 2800 gjelder aksjeselskap (AS/ASA), ikke {form}."
        )


# --- Input & view dataclasses ----------------------------------------------------


@dataclass(frozen=True)
class LoanCreateInput:
    name: str
    lender_name: str
    loan_type: LoanType
    repayment_type: RepaymentType
    start_date: date
    principal_amount: Decimal = ZERO
    annual_interest_rate: Decimal = ZERO
    term_months: int | None = None
    first_payment_date: date | None = None
    liability_account_number: str | None = None
    interest_account_number: str | None = None
    party_id: int | None = None
    monthly_fee: Decimal = ZERO
    notes: str | None = None


@dataclass(frozen=True)
class LoanUpdateInput:
    name: str
    lender_name: str
    loan_type: LoanType
    liability_account_number: str
    interest_account_number: str
    party_id: int | None
    principal_amount: Decimal
    annual_interest_rate: Decimal
    term_months: int | None
    repayment_type: RepaymentType
    start_date: date
    first_payment_date: date | None
    monthly_fee: Decimal
    notes: str | None


@dataclass(frozen=True)
class LoanEventView:
    id: int
    loan_id: int
    event_type: LoanEventType
    event_date: date
    principal_amount: Decimal
    interest_amount: Decimal
    fee_amount: Decimal
    total_amount: Decimal
    settlement_mode: LoanInterestSettlement
    interest_account_number: str | None
    transaction_id: int | None
    voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    reversed: bool
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class LoanView:
    id: int
    company_id: int
    journal: str
    name: str
    lender_name: str
    party_id: int | None
    party_name: str | None
    loan_type: LoanType
    liability_account_number: str
    interest_account_number: str
    principal_amount: Decimal
    annual_interest_rate: Decimal
    term_months: int | None
    repayment_type: RepaymentType
    start_date: date
    first_payment_date: date | None
    monthly_fee: Decimal
    status: LoanStatus
    notes: str | None
    drawdown_transaction_id: int | None
    drawdown_voucher_no: str | None
    drawdown_booked: bool
    principal_expanded: Decimal
    principal_repaid: Decimal
    interest_paid: Decimal
    fees_paid: Decimal
    remaining_principal: Decimal
    posted_termin_count: int
    next_instalment: schedule_engine.NextInstalmentSuggestion | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    events: list[LoanEventView]


@dataclass(frozen=True)
class DividendCreateInput:
    fiscal_year: int
    decision_date: date
    kind: DividendKind
    total_amount: Decimal
    notes: str | None = None


@dataclass(frozen=True)
class DividendPayoutView:
    id: int
    decision_id: int
    paid_on: date
    amount: Decimal
    payment_account: str
    transaction_id: int | None
    voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    reversed: bool
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class DividendView:
    id: int
    company_id: int
    journal: str
    fiscal_year: int
    decision_date: date
    kind: DividendKind
    total_amount: Decimal
    paid_amount: Decimal
    remaining_amount: Decimal
    status: DividendStatus
    provision_transaction_id: int | None
    provision_voucher_no: str | None
    provision_reversal_id: int | None
    provision_reversal_voucher_no: str | None
    notes: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    payouts: list[DividendPayoutView]


# --- Internal helpers ------------------------------------------------------------


def _check_money(value: Decimal, *, label: str, allow_zero: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidLoanDataError(f"{label} må være et gyldig desimaltall")
    exp = value.as_tuple().exponent
    if not isinstance(exp, int) or exp < -2:
        raise InvalidLoanDataError(f"{label} kan ikke ha mer enn to desimaler (øre)")
    if allow_zero:
        if value < ZERO:
            raise InvalidLoanDataError(f"{label} kan ikke være negativt")
    elif value <= ZERO:
        raise InvalidLoanDataError(f"{label} må være større enn null")
    return value.quantize(ORE)


def _check_explanation(explanation: str) -> str:
    cleaned = explanation.strip()
    if len(cleaned) < MIN_EXPLANATION:
        raise InvalidLoanDataError(
            f"reversering krever en skriftlig begrunnelse på minst {MIN_EXPLANATION} tegn"
        )
    if len(cleaned) > MAX_EXPLANATION:
        raise InvalidLoanDataError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")
    return cleaned


async def _laan_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == LAAN_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=LAAN_JOURNAL_ID,
            description=LAAN_JOURNAL_DESCRIPTION,
            journal_type=LAAN_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _ensure_known_active_account(
    db: AsyncSession, *, company: Company, number: str
) -> Account:
    account = await kontoplan.ensure_seeded_account(db, company=company, number=number)
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {number} er deaktivert. Aktiver den i kontoplanen før du bokfører"
        )
    return account


async def _validate_liability_account(
    db: AsyncSession, *, company: Company, account_number: str
) -> str:
    cleaned = account_number.strip()
    if not cleaned:
        raise InvalidLoanDataError("gjeldskonto må oppgis")
    if cleaned in _FORBIDDEN_LOAN_ACCOUNTS:
        raise InvalidLoanDataError(
            f"konto {cleaned} brukes til reskontro, mva, skatt, lønn eller utbytte og "
            "kan ikke brukes som lånekonto"
        )
    existing = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if existing is not None:
        if not existing.is_active:
            raise InactiveAccountError(
                f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
            )
        if existing.account_type is not AccountType.GJELD:
            raise InvalidLoanDataError(
                f"konto {cleaned} er ikke en gjeldskonto; lån må føres mot en gjeldskonto "
                "(for eksempel 2220, 2240, 2255, 2290, 2380 eller 2915)"
            )
        return cleaned
    seeded = LAAN_ACCOUNTS_BY_NUMBER.get(cleaned)
    if seeded is not None and seeded.account_type is AccountType.GJELD:
        return cleaned
    raise AccountNotFoundError(
        f"kontoplanen har ingen gjeldskonto {cleaned}. Opprett kontoen under Kontoplan, "
        "eller bruk en standard lånekonto (2220, 2240, 2255, 2290, 2380 eller 2915)"
    )


async def _validate_interest_account(
    db: AsyncSession, *, company: Company, account_number: str
) -> str:
    cleaned = account_number.strip()
    if not cleaned:
        raise InvalidLoanDataError("rentekonto må oppgis")
    existing = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if existing is not None:
        if not existing.is_active:
            raise InactiveAccountError(
                f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
            )
        if existing.account_type is not AccountType.KOSTNAD or not cleaned.startswith("81"):
            raise InvalidLoanDataError(
                f"konto {cleaned} kan ikke brukes som rentekonto; bruk en aktiv "
                "finanskostnadskonto i 81xx-serien (for eksempel 8150, 8159 eller 8130)"
            )
        return cleaned
    if cleaned in _KNOWN_INTEREST_ACCOUNTS:
        return cleaned
    raise AccountNotFoundError(
        f"kontoplanen har ingen rentekonto {cleaned}. Opprett kontoen under Kontoplan, "
        "eller bruk en standard rentekonto (8150, 8159 eller 8130)"
    )


async def _resolve_interest_account_for_posting(
    db: AsyncSession, *, company: Company, account_number: str
) -> Account:
    cleaned = await _validate_interest_account(db, company=company, account_number=account_number)
    if cleaned in _KNOWN_INTEREST_ACCOUNTS:
        return await _ensure_known_active_account(db, company=company, number=cleaned)
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen rentekonto {cleaned}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før du bokfører"
        )
    return account


async def _resolve_liability_account_for_posting(
    db: AsyncSession, *, company: Company, account_number: str
) -> Account:
    if account_number in LAAN_ACCOUNTS_BY_NUMBER or account_number == BANK_LOAN_ACCOUNT:
        return await _ensure_known_active_account(db, company=company, number=account_number)
    account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == account_number
        )
    )
    if account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {account_number}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {account_number} er deaktivert. Aktiver den i kontoplanen før du bokfører"
        )
    return account


async def _resolve_payment_account(
    db: AsyncSession, *, company: Company, payment_account: str | None
) -> Account:
    number = (payment_account or BANK_ACCOUNT).strip() or BANK_ACCOUNT
    if number in {BANK_ACCOUNT, CASH_ACCOUNT}:
        return await _ensure_known_active_account(db, company=company, number=number)
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == number)
    )
    if account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen betalingskonto {number}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {number} er deaktivert. Aktiver den i kontoplanen, eller bruk 1920"
        )
    if not kontoplan.counts_as_bank(account):
        raise InvalidLoanDataError(
            f"konto {number} er ikke en bank- eller kassekonto (bruk 1920, 1900 eller en "
            "konto merket som bankkonto i kontoplanen)"
        )
    return account


async def _party_names(
    db: AsyncSession, *, company: Company, party_ids: set[int]
) -> dict[int, str]:
    if not party_ids:
        return {}
    rows = await db.execute(
        select(Party.id, Party.name).where(Party.company_id == company.id, Party.id.in_(party_ids))
    )
    return {int(pid): str(name) for pid, name in rows}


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


def _dividend_paid_amount(decision: DividendDecision) -> Decimal:
    return sum(
        (p.amount for p in decision.payouts if p.reversal_transaction_pk is None),
        ZERO,
    )


def _build_dividend_view(
    decision: DividendDecision,
    *,
    voucher_nos: dict[int, str],
    user_names: dict[int, str],
) -> DividendView:
    paid = _dividend_paid_amount(decision)
    if decision.status == DividendStatus.REVERSERT.value:
        remaining = ZERO
    else:
        remaining = max(ZERO, decision.total_amount - paid)
    payout_views = [
        DividendPayoutView(
            id=p.id,
            decision_id=p.decision_id,
            paid_on=p.paid_on,
            amount=p.amount,
            payment_account=p.payment_account,
            transaction_id=p.transaction_pk,
            voucher_no=(
                voucher_nos.get(p.transaction_pk) if p.transaction_pk is not None else None
            ),
            reversal_transaction_id=p.reversal_transaction_pk,
            reversal_voucher_no=(
                voucher_nos.get(p.reversal_transaction_pk)
                if p.reversal_transaction_pk is not None
                else None
            ),
            reversed=p.reversal_transaction_pk is not None,
            created_by_id=p.created_by_user_id,
            created_by_name=(
                user_names.get(p.created_by_user_id) if p.created_by_user_id is not None else None
            ),
            created_at=p.created_at,
        )
        for p in decision.payouts
    ]
    return DividendView(
        id=decision.id,
        company_id=decision.company_id,
        journal=LAAN_JOURNAL_ID,
        fiscal_year=decision.fiscal_year,
        decision_date=decision.decision_date,
        kind=DividendKind(decision.kind),
        total_amount=decision.total_amount,
        paid_amount=paid,
        remaining_amount=remaining,
        status=DividendStatus(decision.status),
        provision_transaction_id=decision.provision_transaction_pk,
        provision_voucher_no=(
            voucher_nos.get(decision.provision_transaction_pk)
            if decision.provision_transaction_pk is not None
            else None
        ),
        provision_reversal_id=decision.provision_reversal_pk,
        provision_reversal_voucher_no=(
            voucher_nos.get(decision.provision_reversal_pk)
            if decision.provision_reversal_pk is not None
            else None
        ),
        notes=decision.notes,
        created_by_id=decision.created_by_user_id,
        created_by_name=(
            user_names.get(decision.created_by_user_id)
            if decision.created_by_user_id is not None
            else None
        ),
        created_at=decision.created_at,
        payouts=payout_views,
    )


# --- Loan lookup helpers (used by API and approval_targets) ----------------------


async def get_loan_row(
    db: AsyncSession, *, company: Company, loan_id: int, for_update: bool = False
) -> CompanyLoan:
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
    db: AsyncSession, *, company: Company, loan_event_id: int, loan_id: int | None = None
) -> CompanyLoanEvent:
    query = select(CompanyLoanEvent).where(
        CompanyLoanEvent.id == loan_event_id,
        CompanyLoanEvent.company_id == company.id,
    )
    if loan_id is not None:
        query = query.where(CompanyLoanEvent.loan_id == loan_id)
    event = await db.scalar(query)
    if event is None:
        raise LoanEventNotFoundError("finner ikke lånehendelsen i dette regnskapet")
    return event


async def get_dividend_row(
    db: AsyncSession, *, company: Company, dividend_id: int, for_update: bool = False
) -> DividendDecision:
    stmt = (
        select(DividendDecision)
        .options(selectinload(DividendDecision.payouts))
        .execution_options(populate_existing=True)
        .where(DividendDecision.id == dividend_id, DividendDecision.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    decision = await db.scalar(stmt)
    if decision is None:
        raise DividendNotFoundError("finner ikke utbyttevedtaket i dette regnskapet")
    return decision


async def get_dividend_payout_row(
    db: AsyncSession,
    *,
    company: Company,
    dividend_payout_id: int,
    dividend_id: int | None = None,
) -> DividendPayout:
    query = select(DividendPayout).where(
        DividendPayout.id == dividend_payout_id,
        DividendPayout.company_id == company.id,
    )
    if dividend_id is not None:
        query = query.where(DividendPayout.decision_id == dividend_id)
    payout = await db.scalar(query)
    if payout is None:
        raise DividendPayoutNotFoundError("finner ikke utbytteutbetalingen i dette regnskapet")
    return payout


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


async def update_loan(
    db: AsyncSession,
    *,
    company: Company,
    loan_id: int,
    data: LoanUpdateInput,
) -> CompanyLoan:
    """Update contract parameters on an existing loan without altering posted vouchers.

    Posted ``LAAN`` vouchers stay immutable under bokføringsloven. Forward-looking
    schedule parameters (dates, interest rate, interest account, term length,
    repayment method, fee, name, lender, party, notes) can always be corrected;
    liability account and initial principal are locked once active booked events
    depend on them.
    """
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke endres")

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

    active_events = [ev for ev in loan.events if ev.reversal_transaction_pk is None]
    has_active_events = bool(active_events) or loan.drawdown_transaction_pk is not None
    drawdown_booked, principal_expanded, principal_repaid, _, _, _, _, _ = _loan_metrics(loan)

    liability_number = data.liability_account_number.strip()
    if liability_number != loan.liability_account_number:
        if has_active_events:
            raise LoanStateError(
                "kan ikke endre gjeldskonto når lånet har aktive bokførte hendelser"
            )
        liability_number = await _validate_liability_account(
            db, company=company, account_number=liability_number
        )

    interest_number = await _validate_interest_account(
        db, company=company, account_number=data.interest_account_number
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
    if data.party_id is not None:
        party = await parties.get_party(db, company=company, party_pk=data.party_id)

    loan.name = name
    loan.lender_name = lender_name
    loan.party_id = party.id if party is not None else None
    loan.loan_type = data.loan_type.value
    loan.liability_account_number = liability_number
    loan.interest_account_number = interest_number
    loan.principal_amount = principal
    loan.annual_interest_rate = rate
    loan.term_months = term_months
    loan.repayment_type = data.repayment_type.value
    loan.start_date = data.start_date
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

    # Validate every original voucher, financial year, and period lock upfront
    # so the operation is strictly all-or-nothing.
    targets: list[tuple[Transaction, int]] = []
    for tx_pk in active_tx_pks:
        original = await ledger_service.get_voucher(db, company=company, voucher_pk=tx_pk)
        financial_year = await ledger_service.ensure_financial_year(
            db, company, original.financial_year, on=original.gl_posting_date
        )
        targets.append((original, financial_year.year))

    reversals: list[Transaction] = []
    for original, fy_year in targets:
        reversal = posting.build_reversal(
            original,
            transaction_id=await ledger_service._next_voucher_number(
                db, original.journal_id, fy_year
            ),
            gl_posting_date=original.gl_posting_date,
            period=original.period,
            financial_year=fy_year,
            description=f"Reversering av {original.transaction_id}: {original.description}"[:255],
        )
        reversal.reverses_transaction_pk = original.id
        reversal.created_by_user_id = reversed_by_user_id
        posting.post(reversal)
        db.add(reversal)
        await db.flush()
        await _write_explanation(db, company, reversal, cleaned)
        reversals.append(reversal)

    deleted_id = loan.id
    deleted_name = loan.name
    await db.delete(loan)
    await db.flush()
    return deleted_id, deleted_name, reversals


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
    voucher_text = (description or f"Låneutbetaling: {loan.name} ({loan.lender_name})").strip()[
        :255
    ]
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
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke utvides")

    expansion_amount = _check_money(amount, label="beløp", allow_zero=False)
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
    voucher_text = (description or f"Utvidelse av lån: {loan.name} ({loan.lender_name})").strip()[
        :255
    ]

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
) -> tuple[CompanyLoan, CompanyLoanEvent, Transaction]:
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
    voucher_text = (description or f"{default_prefix}: {loan.name}").strip()[:255]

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
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    if loan.status == LoanStatus.AVSLUTTET.value:
        raise LoanStateError("lånet er avsluttet og kan ikke bokføre renter eller gebyr")

    interest = _check_money(interest_amount, label="renter", allow_zero=True)
    fee = _check_money(fee_amount, label="gebyr", allow_zero=True)
    total = interest + fee
    if total <= ZERO:
        raise InvalidLoanDataError("summen av renter og gebyr må være større enn null")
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
    voucher_text = (description or f"{default_prefix}: {loan.name}").strip()[:255]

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
    # Resolve both IDs under company_id before judging state so sibling-company
    # probes always receive 404 regardless of state.
    loan = await get_loan_row(db, company=company, loan_id=loan_id, for_update=True)
    event = await get_loan_event_row(
        db, company=company, loan_event_id=loan_event_id, loan_id=loan.id
    )
    cleaned = _check_explanation(explanation)
    if event.transaction_pk is None or event.reversal_transaction_pk is not None:
        raise LoanStateError("lånehendelsen er allerede reversert eller har ikke noe bilag")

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
    await db.flush()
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


# --- AS Dividend service operations ----------------------------------------------


async def list_dividends(db: AsyncSession, *, company: Company) -> list[DividendView]:
    decisions = list(
        await db.scalars(
            select(DividendDecision)
            .options(selectinload(DividendDecision.payouts))
            .where(DividendDecision.company_id == company.id)
            .order_by(
                DividendDecision.fiscal_year.desc(),
                DividendDecision.decision_date.desc(),
                DividendDecision.id.desc(),
            )
        )
    )
    tx_ids: set[int] = set()
    user_ids: set[int] = set()
    for d in decisions:
        if d.provision_transaction_pk is not None:
            tx_ids.add(d.provision_transaction_pk)
        if d.provision_reversal_pk is not None:
            tx_ids.add(d.provision_reversal_pk)
        if d.created_by_user_id is not None:
            user_ids.add(d.created_by_user_id)
        for p in d.payouts:
            if p.transaction_pk is not None:
                tx_ids.add(p.transaction_pk)
            if p.reversal_transaction_pk is not None:
                tx_ids.add(p.reversal_transaction_pk)
            if p.created_by_user_id is not None:
                user_ids.add(p.created_by_user_id)
    voucher_nos = await _voucher_numbers(db, company, tx_ids)
    user_names = await _user_names(db, user_ids)
    return [
        _build_dividend_view(d, voucher_nos=voucher_nos, user_names=user_names) for d in decisions
    ]


async def get_dividend(db: AsyncSession, *, company: Company, dividend_id: int) -> DividendView:
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id)
    tx_ids: set[int] = set()
    user_ids: set[int] = set()
    if decision.provision_transaction_pk is not None:
        tx_ids.add(decision.provision_transaction_pk)
    if decision.provision_reversal_pk is not None:
        tx_ids.add(decision.provision_reversal_pk)
    if decision.created_by_user_id is not None:
        user_ids.add(decision.created_by_user_id)
    for p in decision.payouts:
        if p.transaction_pk is not None:
            tx_ids.add(p.transaction_pk)
        if p.reversal_transaction_pk is not None:
            tx_ids.add(p.reversal_transaction_pk)
        if p.created_by_user_id is not None:
            user_ids.add(p.created_by_user_id)
    voucher_nos = await _voucher_numbers(db, company, tx_ids)
    user_names = await _user_names(db, user_ids)
    return _build_dividend_view(decision, voucher_nos=voucher_nos, user_names=user_names)


async def create_dividend(
    db: AsyncSession,
    *,
    company: Company,
    data: DividendCreateInput,
    created_by_user_id: int | None,
) -> DividendDecision:
    _require_as_for_dividend(company)
    if not 2000 <= data.fiscal_year <= 2100:
        raise InvalidLoanDataError("regnskapsåret må være mellom 2000 og 2100")
    amount = _check_money(data.total_amount, label="utbyttebeløp", allow_zero=False)
    notes = (data.notes or "").strip() or None
    if notes is not None and len(notes) > MAX_NOTES:
        raise InvalidLoanDataError(f"notatet kan være høyst {MAX_NOTES} tegn")

    decision = DividendDecision(
        company_id=company.id,
        fiscal_year=data.fiscal_year,
        decision_date=data.decision_date,
        kind=data.kind.value,
        total_amount=amount,
        status=DividendStatus.UTKAST.value,
        notes=notes,
        created_by_user_id=created_by_user_id,
    )
    db.add(decision)
    await db.flush()
    return decision


async def delete_dividend(db: AsyncSession, *, company: Company, dividend_id: int) -> None:
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    if (
        decision.status != DividendStatus.UTKAST.value
        or decision.provision_transaction_pk is not None
        or decision.payouts
    ):
        raise DividendStateError(
            "kan ikke slette et utbyttevedtak som er bokført. "
            "Reverser utbetalinger og avsetning i stedet"
        )
    await db.delete(decision)
    await db.flush()


async def book_dividend_provision(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    posting_date: date | None = None,
    booked_by_user_id: int | None = None,
) -> tuple[DividendDecision, Transaction]:
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    _require_as_for_dividend(company)
    if (
        decision.status != DividendStatus.UTKAST.value
        or decision.provision_transaction_pk is not None
    ):
        raise DividendStateError("utbytteavsetningen er allerede bokført eller reversert")

    kind = DividendKind(decision.kind)
    effective_date = posting_date or (
        date(decision.fiscal_year, 12, 31)
        if kind is DividendKind.ORDINAERT
        else decision.decision_date
    )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, effective_date.year, on=effective_date
    )
    disp_acc = await _ensure_known_active_account(
        db, company=company, number=DIVIDEND_DISPOSITION_ACCOUNT
    )
    payable_acc = await _ensure_known_active_account(
        db, company=company, number=DIVIDEND_PAYABLE_ACCOUNT
    )
    journal = await _laan_journal(db, company)

    kind_labels = {
        DividendKind.ORDINAERT: "Ordinært utbytte",
        DividendKind.TILLEGGSUTBYTTE: "Tilleggsutbytte",
        DividendKind.EKSTRAORDINAERT: "Ekstraordinært utbytte",
    }
    voucher_text = f"Avsatt {kind_labels[kind].lower()} {decision.fiscal_year}"[:255]
    amount = decision.total_amount.quantize(ORE)

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=effective_date.month,
        transaction_date=effective_date,
        gl_posting_date=effective_date,
        description=voucher_text,
        voucher_type=DIVIDEND_PROVISION_VOUCHER_TYPE,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=disp_acc,
            description=voucher_text,
            debit=amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=payable_acc,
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
        f"Avsetning av {kind_labels[kind].lower()} for regnskapsåret {decision.fiscal_year} "
        f"(vedtatt {decision.decision_date:%d.%m.%Y}): {amount:.2f} kr (Debet 8920 / Kredit 2800).",
    )

    decision.provision_transaction_pk = tx.id
    decision.status = DividendStatus.AVSATT.value
    await db.flush()
    return decision, tx


async def book_dividend_payout(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    paid_on: date,
    amount: Decimal,
    payment_account: str = BANK_ACCOUNT,
    booked_by_user_id: int | None = None,
) -> tuple[DividendDecision, DividendPayout, Transaction]:
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    _require_as_for_dividend(company)
    if (
        decision.provision_transaction_pk is None
        or decision.provision_reversal_pk is not None
        or decision.status
        not in (DividendStatus.AVSATT.value, DividendStatus.DELVIS_UTBETALT.value)
    ):
        raise DividendStateError(
            "utbytte må være avsatt (og ikke ferdig utbetalt eller reversert) "
            "før utbetaling kan bokføres"
        )

    payout_amount = _check_money(amount, label="utbetalingsbeløp", allow_zero=False)
    already_paid = _dividend_paid_amount(decision)
    remaining = max(ZERO, decision.total_amount - already_paid)
    if payout_amount > remaining:
        raise DividendStateError(
            f"utbetalingsbeløpet ({payout_amount:.2f} kr) overstiger gjenstående ubetalt utbytte "
            f"({remaining:.2f} kr)"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, paid_on.year, on=paid_on
    )
    payable_acc = await _ensure_known_active_account(
        db, company=company, number=DIVIDEND_PAYABLE_ACCOUNT
    )
    bank_acc = await _resolve_payment_account(db, company=company, payment_account=payment_account)
    journal = await _laan_journal(db, company)

    voucher_text = f"Utbetaling av utbytte ({decision.fiscal_year})"[:255]
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=paid_on.month,
        transaction_date=paid_on,
        gl_posting_date=paid_on,
        description=voucher_text,
        voucher_type=DIVIDEND_PAYOUT_VOUCHER_TYPE,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=payable_acc,
            description=voucher_text,
            debit=payout_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=bank_acc,
            description=voucher_text,
            debit=ZERO,
            credit=payout_amount,
        ),
    ]
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"Utbetaling av utbytte for {decision.fiscal_year}: {payout_amount:.2f} kr "
        f"(Debet 2800 / Kredit {bank_acc.account_number}).",
    )

    payout = DividendPayout(
        company_id=company.id,
        decision_id=decision.id,
        paid_on=paid_on,
        amount=payout_amount,
        payment_account=bank_acc.account_number,
        transaction_pk=tx.id,
        created_by_user_id=booked_by_user_id,
    )
    db.add(payout)
    decision.payouts.append(payout)
    new_paid = already_paid + payout_amount
    decision.status = (
        DividendStatus.UTBETALT.value
        if new_paid >= decision.total_amount
        else DividendStatus.DELVIS_UTBETALT.value
    )
    await db.flush()
    return decision, payout, tx


async def reverse_dividend_payout(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    dividend_payout_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[DividendDecision, DividendPayout, Transaction]:
    # Resolve both IDs under company_id before judging state so sibling-company
    # probes always receive 404.
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    payout = await get_dividend_payout_row(
        db,
        company=company,
        dividend_payout_id=dividend_payout_id,
        dividend_id=decision.id,
    )
    cleaned = _check_explanation(explanation)
    if payout.transaction_pk is None or payout.reversal_transaction_pk is not None:
        raise DividendStateError("utbytteutbetalingen er allerede reversert eller mangler bilag")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=payout.transaction_pk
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
    await db.flush()
    await _write_explanation(db, company, reversal, cleaned)

    payout.reversal_transaction_pk = reversal.id
    active_paid = _dividend_paid_amount(decision)
    if active_paid <= ZERO:
        decision.status = DividendStatus.AVSATT.value
    elif active_paid < decision.total_amount:
        decision.status = DividendStatus.DELVIS_UTBETALT.value
    else:
        decision.status = DividendStatus.UTBETALT.value
    await db.flush()
    return decision, payout, reversal


async def reverse_dividend_provision(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[DividendDecision, Transaction]:
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    cleaned = _check_explanation(explanation)
    if decision.provision_transaction_pk is None or decision.provision_reversal_pk is not None:
        raise DividendStateError("utbytteavsetningen er ikke bokført eller er allerede reversert")
    if any(p.reversal_transaction_pk is None for p in decision.payouts):
        raise DividendStateError(
            "alle utbetalinger må reverseres før selve utbytteavsetningen kan reverseres"
        )

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=decision.provision_transaction_pk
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
    await db.flush()
    await _write_explanation(db, company, reversal, cleaned)

    decision.provision_reversal_pk = reversal.id
    decision.status = DividendStatus.REVERSERT.value
    await db.flush()
    return decision, reversal
