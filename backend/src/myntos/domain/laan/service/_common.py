"""Shared constants, dataclasses, and ledger/account helpers for loans and dividends."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.laan import schedule as schedule_engine
from myntos.domain.laan.errors import InvalidLoanDataError
from myntos.domain.laan.models import (
    DividendKind,
    DividendStatus,
    LoanEventType,
    LoanInterestSettlement,
    LoanStatus,
    LoanType,
    RepaymentType,
)
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import (
    ACCRUED_INTEREST_ACCOUNT,
    AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    BANK_ACCOUNT,
    BANK_LOAN_ACCOUNT,
    CASH_ACCOUNT,
    CUSTOMER_ADVANCE_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    EMPLOYEE_PAYABLES_ACCOUNT,
    GROUP_INTEREST_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    INTEREST_EXPENSE_ACCOUNT,
    LAAN_ACCOUNTS_BY_NUMBER,
    LAAN_JOURNAL_DESCRIPTION,
    LAAN_JOURNAL_ID,
    LAAN_JOURNAL_TYPE,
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
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    CompanyNotFoundError,
    InactiveAccountError,
)
from myntos.domain.ledger.lookups import MAX_EXPLANATION as MAX_EXPLANATION
from myntos.domain.ledger.models import Account, AccountType, Company, Journal, Party

ZERO = Decimal("0.00")
ORE = Decimal("0.01")

MAX_NAME = 200
MAX_NOTES = 1000
MIN_EXPLANATION = 10
_MAX_PG_INT32 = 2_147_483_647
_CTRL_SINGLE_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_MULTI_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _is_valid_pg_int32(value: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _reject_control_chars(value: str | None, *, multiline: bool = False) -> None:
    if value is None:
        return
    pattern = _CTRL_MULTI_RE if multiline else _CTRL_SINGLE_RE
    if pattern.search(value):
        raise InvalidLoanDataError("feltet inneholder ugyldige tegn")


async def _lock_open_company(db: AsyncSession, company: Company) -> Company:
    """Lock ``Company`` ``FOR UPDATE`` and refuse concurrently closed books."""
    locked = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return locked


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
class LoanPatchInput:
    """Partial fields for PATCHing a loan under ``FOR UPDATE``."""

    name: str | None = None
    lender_name: str | None = None
    loan_type: LoanType | None = None
    liability_account_number: str | None = None
    interest_account_number: str | None = None
    party_id: int | None = None
    principal_amount: Decimal | None = None
    annual_interest_rate: Decimal | None = None
    term_months: int | None = None
    repayment_type: RepaymentType | None = None
    start_date: date | None = None
    first_payment_date: date | None = None
    monthly_fee: Decimal | None = None
    notes: str | None = None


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


_check_money = schedule_engine._check_money


def _check_explanation(explanation: str) -> str:
    _reject_control_chars(explanation, multiline=True)
    cleaned = explanation.strip()
    if len(cleaned) < MIN_EXPLANATION:
        raise InvalidLoanDataError(
            f"reversering krever en skriftlig begrunnelse på minst {MIN_EXPLANATION} tegn"
        )
    if len(cleaned) > MAX_EXPLANATION:
        raise InvalidLoanDataError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")
    return cleaned


async def _laan_journal(db: AsyncSession, company: Company) -> Journal:
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == LAAN_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=LAAN_JOURNAL_ID,
            description=LAAN_JOURNAL_DESCRIPTION,
            journal_type=LAAN_JOURNAL_TYPE,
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


_ensure_known_active_account = kontoplan.ensure_known_active_account


async def _validate_liability_account(
    db: AsyncSession, *, company: Company, account_number: str
) -> str:
    _reject_control_chars(account_number)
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
    _reject_control_chars(account_number)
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
    _reject_control_chars(payment_account)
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
