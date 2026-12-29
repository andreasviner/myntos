"""Shared double-entry planning and posting helpers for oppgjor vouchers.

Both daily cash Z-reports (dagsoppgjør) and payment-service settlements
(betalingsoppgjør) post balanced, immutable double-entry vouchers into journal
``BILAG`` with zero extra database tables. Keeping account lookup, VAT code
checks, period warnings and voucher posting in one place keeps previews and
bookings guaranteed to produce identical lines down to the øre.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import kontoplan, period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    KNOWN_ACCOUNTS,
    OPPGJOR_JOURNAL_DESCRIPTION,
    OPPGJOR_JOURNAL_ID,
    OPPGJOR_JOURNAL_TYPE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    InvalidAccountNumberError,
    InvalidAmountError,
    TaxCodeNotAllowedError,
    UnknownTaxCodeError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.oppgjor.errors import InvalidOppgjorError

ZERO = Decimal("0.00")
ORE = Decimal("0.01")

#: Output/exempt sales VAT codes supported in Z-reports and payment settlements.
ALLOWED_SALES_TAX_CODES: frozenset[str] = frozenset({"3", "31", "33", "5", "6", "0"})

#: Maximum SAF-T SourceDocumentID length (SAFmiddle1textType).
MAX_SOURCE_DOCUMENT_ID_LEN = 35

_DEFAULT_INCOME_BY_TAX_CODE: dict[str, tuple[str, ...]] = {
    "3": ("3000",),
    "31": ("3010", "3000"),
    "33": ("3020", "3000"),
    "5": ("3100", "3000"),
    "6": ("3200", "3100", "3000"),
    "0": ("3100", "3000"),
}


@dataclass(frozen=True)
class PlannedVoucherLine:
    """One balanced ledger line, identical between preview and posted voucher."""

    account_number: str
    account_description: str
    description: str
    debit: Decimal
    credit: Decimal
    tax_code: str | None = None
    tax_rate: Decimal | None = None
    tax_base: Decimal | None = None
    debit_tax_amount: Decimal | None = None
    credit_tax_amount: Decimal | None = None


@dataclass(frozen=True)
class BookedOppgjorVoucher:
    """The immutable posted voucher returned after booking a Z-report or settlement."""

    voucher_id: int
    voucher_no: str
    journal_id: str
    voucher_type: str
    settlement_date: date
    description: str
    source_document_id: str | None
    total_debit: Decimal
    total_credit: Decimal
    lines: tuple[PlannedVoucherLine, ...]


def _reject_nul(value: str | None) -> str | None:
    if value is not None and "\x00" in value:
        raise InvalidOppgjorError("feltet inneholder ugyldige tegn")
    return value


def check_money(value: Decimal, *, label: str, allow_zero: bool = False) -> Decimal:
    """Validate a monetary Decimal in whole øre (at most 2 decimal places)."""
    if not isinstance(value, Decimal):
        raise InvalidAmountError(f"{label} må være et desimaltall")
    if not value.is_finite():
        raise InvalidAmountError("beløpet er ugyldig eller for stort")
    if abs(value.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
        raise InvalidAmountError("beløpet er for stort")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError(f"{label} kan ikke ha brøkdeler av et øre")
    if allow_zero:
        if value < ZERO:
            raise InvalidAmountError(f"{label} kan ikke være negativt")
    elif value <= ZERO:
        raise InvalidAmountError(f"{label} må være større enn null")
    return value.quantize(ORE)


def check_computed_money(value: Decimal) -> Decimal:
    """Reject computed totals/variances that overflow posting Decimal bounds (422, never 500)."""
    if not value.is_finite() or abs(value.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
        raise InvalidAmountError("beløpet er for stort")
    return value


def clean_source_document_id(value: str | None, *, label: str) -> str | None:
    """Trim and validate an optional SAF-T SourceDocumentID (max 35 characters)."""
    if value is None:
        return None
    _reject_nul(value)
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_SOURCE_DOCUMENT_ID_LEN:
        raise InvalidOppgjorError(
            f"{label} kan være høyst {MAX_SOURCE_DOCUMENT_ID_LEN} tegn (SAF-T-grense)"
        )
    return cleaned


def default_income_account(tax_code: str, accounts: dict[str, Account]) -> str:
    """Pick the default NS 4102 sales account matching ``tax_code``."""
    candidates = _DEFAULT_INCOME_BY_TAX_CODE.get(tax_code, ("3000",))
    for number in candidates:
        existing = accounts.get(number)
        if existing is not None and existing.is_active:
            return number
    return candidates[0]


async def load_accounts_by_number(
    db: AsyncSession, company: Company, *, populate_existing: bool = False
) -> dict[str, Account]:
    """Load all accounts for ``company`` keyed by four-digit account number."""
    stmt = select(Account).where(Account.company_id == company.id)
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    rows = await db.scalars(stmt)
    return {account.account_number: account for account in rows}


async def load_tax_codes_by_code(
    db: AsyncSession,
    company: Company,
    codes: set[str],
    *,
    populate_existing: bool = False,
) -> dict[str, TaxCode]:
    """Load requested VAT codes with their date-effective rate rows."""
    if not codes:
        return {}
    stmt = (
        select(TaxCode)
        .where(TaxCode.company_id == company.id, TaxCode.code.in_(codes))
        .options(selectinload(TaxCode.rates))
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    rows = await db.scalars(stmt)
    return {tax.code: tax for tax in rows}


def validate_sales_tax_code(
    company: Company, code: str, on: date, tax_codes: dict[str, TaxCode]
) -> tuple[TaxCode, Decimal]:
    """Verify ``code`` is an allowed sales VAT code for ``company`` on ``on``."""
    cleaned = code.strip()
    if cleaned not in ALLOWED_SALES_TAX_CODES:
        allowed_text = ", ".join(sorted(ALLOWED_SALES_TAX_CODES))
        raise InvalidOppgjorError(
            f"mva-kode {cleaned!r} kan ikke brukes i oppgjør. Gyldige koder er: {allowed_text}"
        )
    allowed = vatstatus.allowed_tax_codes_on(company, on)
    if allowed is not None and cleaned not in allowed:
        raise TaxCodeNotAllowedError(vatstatus.code_refusal_reason(company, cleaned, on))
    tax = tax_codes.get(cleaned)
    if tax is None:
        raise UnknownTaxCodeError(f"mva-koden {cleaned!r} finnes ikke for dette selskapet")
    rate = posting.rate_on(tax, on)
    return tax, rate


def resolve_account_preview(
    accounts: dict[str, Account],
    number: str,
    *,
    expected_types: frozenset[AccountType],
    allow_locked: bool = False,
    allow_known_seed: bool = False,
    role_label: str,
) -> tuple[str, str, bool]:
    """Validate an account for a read-only preview without mutating the database.

    Returns ``(account_number, description, will_create)``.
    """
    cleaned = number.strip()
    account = accounts.get(cleaned)
    if account is not None:
        if not account.is_active:
            raise InactiveAccountError(
                f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen, "
                "eller velg en annen konto"
            )
        if not allow_locked and cleaned in kontoplan.LOCKED_ACCOUNTS:
            raise InvalidAccountNumberError(
                f"konto {cleaned} brukes av Myntos selv og kan ikke velges som {role_label}"
            )
        if account.account_type not in expected_types:
            raise InvalidAccountNumberError(
                f"konto {cleaned} ({account.description}) har feil kontotype for {role_label}"
            )
        return account.account_number, account.description, False

    if allow_known_seed and cleaned in KNOWN_ACCOUNTS:
        seed = KNOWN_ACCOUNTS[cleaned]
        if seed.account_type not in expected_types:
            raise InvalidAccountNumberError(
                f"konto {cleaned} ({seed.description}) har feil kontotype for {role_label}"
            )
        return seed.number, seed.description, True

    raise AccountNotFoundError(f"kontoplanen har ingen konto {cleaned}")


async def resolve_account_booking(
    db: AsyncSession,
    company: Company,
    accounts: dict[str, Account],
    number: str,
    *,
    expected_types: frozenset[AccountType],
    allow_locked: bool = False,
    allow_known_seed: bool = False,
    role_label: str,
) -> Account:
    """Resolve and (if permitted) auto-seed an account for booking."""
    cleaned = number.strip()
    account = accounts.get(cleaned)
    if account is None and allow_known_seed and cleaned in KNOWN_ACCOUNTS:
        seed = KNOWN_ACCOUNTS[cleaned]
        if seed.account_type not in expected_types:
            raise InvalidAccountNumberError(
                f"konto {cleaned} ({seed.description}) har feil kontotype for {role_label}"
            )
        account = await kontoplan.ensure_seeded_account(db, company=company, number=cleaned)
        accounts[cleaned] = account
    if account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {cleaned}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen, eller velg en annen konto"
        )
    if not allow_locked and cleaned in kontoplan.LOCKED_ACCOUNTS:
        raise InvalidAccountNumberError(
            f"konto {cleaned} brukes av Myntos selv og kan ikke velges som {role_label}"
        )
    if account.account_type not in expected_types:
        raise InvalidAccountNumberError(
            f"konto {cleaned} ({account.description}) har feil kontotype for {role_label}"
        )
    return account


async def period_warnings(db: AsyncSession, company: Company, on: date) -> list[str]:
    """Read-only check of financial year and period locks for previews (mutates nothing)."""
    warnings: list[str] = []
    wound_up = company.wound_up_on
    if wound_up is not None and on > wound_up:
        warnings.append(
            f"Selskapet er oppløst med siste dag {wound_up:%d.%m.%Y}; bokføring etter denne datoen "
            "blir avvist."
        )
        return warnings

    years = {
        row.year: row
        for row in await db.scalars(
            select(FinancialYear).where(FinancialYear.company_id == company.id)
        )
    }
    found = years.get(on.year)
    if found is not None:
        if found.closed_at is not None:
            warnings.append(
                f"Regnskapsåret {on.year} er avsluttet og tar ikke imot nye bilag før det "
                "eventuelt gjenåpnes under Årsavslutning."
            )
    elif years and on.year < min(years):
        warnings.append(
            f"Selskapets første regnskapsår i Myntos er {min(years)}; det går ikke an å bokføre "
            f"på {on.year}."
        )

    if await period_locks.is_period_locked(db, company=company, year=on.year, month=on.month):
        warnings.append(
            f"Måneden {on.year:04d}-{on.month:02d} er låst under Periodelås. Lås den opp før "
            "du bokfører."
        )
    return warnings


async def lock_company_for_oppgjor(
    db: AsyncSession, company: Company, settlement_date: date
) -> None:
    """Acquire canonical ``Company -> FinancialYear -> Journal(BILAG)`` locks before booking.

    Always called before duplicate detection, on-demand account seeding, and
    voucher posting so concurrent requests serialize cleanly without deadlocks
    or duplicate-settlement races. Reloads ``company`` with
    ``populate_existing=True`` so VAT/closure flags reflect post-lock state.
    """
    await db.scalar(
        select(Company)
        .where(Company.id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    await ledger_service.ensure_financial_year(
        db, company, settlement_date.year, on=settlement_date
    )
    await db.scalar(
        select(Journal.id)
        .where(Journal.company_id == company.id, Journal.journal_id == OPPGJOR_JOURNAL_ID)
        .with_for_update()
    )


async def ensure_oppgjor_journal(db: AsyncSession, company: Company) -> Journal:
    """Return the company's ``BILAG`` journal, creating it safely on first use."""
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == OPPGJOR_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=OPPGJOR_JOURNAL_ID,
            description=OPPGJOR_JOURNAL_DESCRIPTION,
            journal_type=OPPGJOR_JOURNAL_TYPE,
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


async def post_oppgjor_voucher(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    agent_key_id: int | None,
    settlement_date: date,
    description: str,
    voucher_type: str,
    source_document_id: str | None,
    planned_lines: Sequence[PlannedVoucherLine],
    accounts: dict[str, Account],
    tax_codes: dict[str, TaxCode],
) -> BookedOppgjorVoucher:
    """Post planned balanced lines as an immutable voucher in journal ``BILAG``.

    Enforces financial-year opening/closing and monthly period locks via
    :func:`myntos.domain.ledger.service.ensure_financial_year` before building
    the voucher, and validates exact double-entry balance via
    :func:`myntos.domain.ledger.posting.post`.
    """
    financial_year = await ledger_service.ensure_financial_year(
        db, company, settlement_date.year, on=settlement_date
    )
    journal = await ensure_oppgjor_journal(db, company)
    voucher_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)

    tx_lines: list[TransactionLine] = []
    for index, planned in enumerate(planned_lines, start=1):
        account = accounts[planned.account_number]
        tx_line = TransactionLine(
            record_id=str(index),
            account=account,
            description=planned.description[:255],
            debit=planned.debit,
            credit=planned.credit,
        )
        if planned.tax_code is not None:
            tax = tax_codes[planned.tax_code]
            assert planned.tax_rate is not None  # noqa: S101
            assert planned.tax_base is not None  # noqa: S101
            tax_amount = (
                planned.debit_tax_amount if planned.debit > ZERO else planned.credit_tax_amount
            )
            assert tax_amount is not None  # noqa: S101
            posting.set_tax_information(
                tx_line,
                tax_code=tax,
                rate=planned.tax_rate,
                basis=planned.tax_base,
                amount=tax_amount,
            )
        tx_lines.append(tx_line)

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year.year,
        period=settlement_date.month,
        transaction_date=settlement_date,
        gl_posting_date=settlement_date,
        description=description.strip()[:255],
        voucher_type=voucher_type,
        source_document_id=source_document_id,
        created_by_user_id=user_id,
    )
    if agent_key_id is not None:
        transaction.created_via_agent_key_id = agent_key_id
    transaction.lines = tx_lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    total_debit, total_credit = posting.totals(transaction)
    return BookedOppgjorVoucher(
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        journal_id=OPPGJOR_JOURNAL_ID,
        voucher_type=voucher_type,
        settlement_date=settlement_date,
        description=transaction.description,
        source_document_id=transaction.source_document_id,
        total_debit=total_debit,
        total_credit=total_credit,
        lines=tuple(planned_lines),
    )
