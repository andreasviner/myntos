"""Shared constants, DTOs, validation helpers, and ledger account resolvers for verdipapirer."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    DIVIDEND_INCOME_ACCOUNT,
    FAIR_VALUE_DECREASE_ACCOUNT,
    FAIR_VALUE_INCREASE_ACCOUNT,
    FINANCIAL_WRITEDOWN_ACCOUNT,
    INTEREST_INCOME_ACCOUNT,
    LONG_TERM_BONDS_ACCOUNT,
    LONG_TERM_SHARES_ACCOUNT,
    MARKET_BONDS_ACCOUNT,
    MARKET_SHARES_ACCOUNT,
    NON_MARKET_SHARES_ACCOUNT,
    OTHER_FINANCE_COST_ACCOUNT,
    OTHER_FINANCE_INCOME_ACCOUNT,
    OTHER_FINANCIAL_INSTRUMENTS_ACCOUNT,
    SECURITY_GAIN_ACCOUNT,
    SECURITY_LOSS_ACCOUNT,
    VERDIPAPIR_ACCOUNTS_BY_NUMBER,
    VERDIPAPIR_JOURNAL_DESCRIPTION,
    VERDIPAPIR_JOURNAL_ID,
    VERDIPAPIR_JOURNAL_TYPE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    CompanyNotFoundError,
    InactiveAccountError,
)
from myntos.domain.ledger.lookups import MAX_EXPLANATION as MAX_EXPLANATION
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TransactionLine,
)
from myntos.domain.verdipapirer.errors import (
    InvalidFormueValuationError,
    InvalidOwnedSecurityError,
)
from myntos.domain.verdipapirer.models import FormueAssetKind, SecurityType

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_QTY_QUANT = Decimal("0.000001")
_ZERO_QTY = Decimal("0")
# Upper bounds matching Numeric(18, 6) quantity storage and safely inside
# posting.MAX_DECIMAL_EXPONENT (10^15) so arithmetic and .quantize() never overflow.
MAX_MONEY = Decimal("999999999999.99")
MAX_QTY = Decimal("999999999999.999999")
# Skatteloven § 2-38 sjette ledd: 3 % of exempt dividends is added back as
# taxable income (giving an effective 97 % exemption outside >90 % tax groups).
FRITAKSMETODEN_THREE_PERCENT = Decimal("0.03")

MIN_EXPLANATION = 10
MAX_NOTE = 500
_MAX_PG_INT32 = 2_147_483_647

_ORGNR_RE = re.compile(r"^\d{9}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_KOMMUNE_RE = re.compile(r"^\d{4}$")
_ISIN_RE = re.compile(r"^[A-Z0-9]{6,32}$")
_CTRL_SINGLE_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_MULTI_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _is_valid_pg_int32(value: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _reject_control_chars(
    value: str | None,
    *,
    multiline: bool = False,
    error: type[Exception] = InvalidOwnedSecurityError,
) -> None:
    if value is None:
        return
    pattern = _CTRL_MULTI_RE if multiline else _CTRL_SINGLE_RE
    if pattern.search(value):
        raise error("feltet inneholder ugyldige tegn")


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


CostMethod = Literal["fifo", "snitt"]

# Standard balance-sheet accounts where owned securities live under NS 4102.
KNOWN_SECURITY_ASSET_ACCOUNTS: frozenset[str] = frozenset(
    {
        LONG_TERM_SHARES_ACCOUNT,
        LONG_TERM_BONDS_ACCOUNT,
        NON_MARKET_SHARES_ACCOUNT,
        MARKET_SHARES_ACCOUNT,
        MARKET_BONDS_ACCOUNT,
        OTHER_FINANCIAL_INSTRUMENTS_ACCOUNT,
    }
)

# Accounts auto-created on demand when booking security gains/losses/dividends/valuations.
KNOWN_SECURITY_PNL_ACCOUNTS: frozenset[str] = frozenset(
    {
        INTEREST_INCOME_ACCOUNT,
        SECURITY_GAIN_ACCOUNT,
        OTHER_FINANCE_INCOME_ACCOUNT,
        FAIR_VALUE_INCREASE_ACCOUNT,
        DIVIDEND_INCOME_ACCOUNT,
        FAIR_VALUE_DECREASE_ACCOUNT,
        FINANCIAL_WRITEDOWN_ACCOUNT,
        SECURITY_LOSS_ACCOUNT,
        OTHER_FINANCE_COST_ACCOUNT,
    }
)


@dataclass(frozen=True)
class SecurityInput:
    """Validated fields for creating or updating an owned security."""

    security_type: str
    name: str
    orgnr: str | None = None
    isin: str | None = None
    country_code: str = "NO"
    quantity: Decimal = Decimal("0")
    acquisition_cost: Decimal = ZERO
    account_code: str = LONG_TERM_SHARES_ACCOUNT
    broker_account_number: str | None = None
    book_value_adjustment: Decimal = ZERO
    # Rule 12 safe default: never grant sktl. § 2-38 fritaksmetoden implicitly.
    fritaksmetoden_eligible: bool = False
    acquired_on: date | None = None
    disposed_on: date | None = None
    realized_gain_loss: Decimal = ZERO
    dividends_received: Decimal = ZERO
    note: str | None = None


@dataclass(frozen=True)
class SecurityPatchInput:
    """Partial fields for PATCHing an owned security under ``FOR UPDATE``."""

    security_type: str | None = None
    name: str | None = None
    orgnr: str | None = None
    isin: str | None = None
    country_code: str | None = None
    quantity: Decimal | None = None
    acquisition_cost: Decimal | None = None
    account_code: str | None = None
    broker_account_number: str | None = None
    book_value_adjustment: Decimal | None = None
    fritaksmetoden_eligible: bool | None = None
    acquired_on: date | None = None
    disposed_on: date | None = None
    realized_gain_loss: Decimal | None = None
    dividends_received: Decimal | None = None
    note: str | None = None


@dataclass(frozen=True)
class FormueValuationInput:
    """Validated fields for creating or updating a tax-wealth valuation."""

    tax_year: int
    asset_kind: str
    label: str
    formue_value: Decimal
    book_value: Decimal = ZERO
    security_id: int | None = None
    fixed_asset_id: int | None = None
    kommune_nr: str | None = None
    gnr_bnr: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class FormueValuationPatchInput:
    """Partial fields for PATCHing a tax-wealth valuation under ``FOR UPDATE``."""

    tax_year: int | None = None
    asset_kind: str | None = None
    security_id: int | None = None
    fixed_asset_id: int | None = None
    label: str | None = None
    kommune_nr: str | None = None
    gnr_bnr: str | None = None
    book_value: Decimal | None = None
    formue_value: Decimal | None = None
    note: str | None = None


@dataclass(frozen=True)
class SecurityPurchaseInput:
    """Validated fields for booking a security purchase into VERD."""

    event_date: date
    quantity: Decimal
    gross_amount: Decimal
    fee_amount: Decimal = ZERO
    payment_account: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class SecuritySaleInput:
    """Validated fields for booking a partial or full security sale into VERD."""

    event_date: date
    quantity: Decimal
    gross_amount: Decimal
    fee_amount: Decimal = ZERO
    payment_account: str | None = None
    cost_method: CostMethod = "fifo"
    note: str | None = None


@dataclass(frozen=True)
class SecurityDividendInput:
    """Validated fields for booking a received dividend or interest payout into VERD."""

    event_date: date
    gross_amount: Decimal
    withholding_tax: Decimal = ZERO
    payment_account: str | None = None
    income_account: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class SecurityValuationInput:
    """Validated fields for booking a fair-value / write-down adjustment into VERD."""

    event_date: date
    new_book_value: Decimal
    note: str | None = None


@dataclass(frozen=True)
class AccountTransferInput:
    """Validated fields for booking a transfer between bank and brokerage (1920 <-> 1960)."""

    occurred_on: date
    from_account: str
    to_account: str
    amount: Decimal
    fee_amount: Decimal = ZERO
    description: str | None = None


@dataclass(frozen=True)
class FritaksmetodenSummary:
    """AS permanent differences derived from fritaksmetoden-eligible holdings."""

    exempt_dividends: Decimal = ZERO
    taxable_three_percent: Decimal = ZERO
    exempt_realized_gain: Decimal = ZERO
    non_deductible_realized_loss: Decimal = ZERO
    security_count: int = 0

    @property
    def has_adjustments(self) -> bool:
        return any(
            (
                self.exempt_dividends,
                self.taxable_three_percent,
                self.exempt_realized_gain,
                self.non_deductible_realized_loss,
            )
        )


@dataclass(frozen=True)
class FormueEntry:
    """Pure tax-wealth valuation entry passed into skattemelding formue builders."""

    asset_kind: str
    label: str
    book_value: Decimal
    formue_value: Decimal
    kommune_nr: str | None = None
    gnr_bnr: str | None = None


@dataclass(frozen=True)
class BrokerAccountBalanceView:
    """One company bank, brokerage (1960), or foreign account with live GL balance."""

    bank_account_id: int | None
    account_kind: str
    account: str | None
    label: str
    currency: str
    ledger_account_number: str
    ledger_account_description: str
    gl_balance: Decimal


@dataclass(frozen=True)
class SecurityGlReconciliationView:
    """Register book value compared against cumulative posted GL balance per account."""

    account_number: str
    description: str
    register_book_value: Decimal
    gl_balance: Decimal
    difference: Decimal
    status: Literal["avstemt", "avvik"]


@dataclass(frozen=True)
class AccountTransferView:
    """One posted bank-to-broker (or inter-account) transfer voucher in VERD."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    from_account: str
    from_account_description: str
    to_account: str
    to_account_description: str
    amount: Decimal
    fee_amount: Decimal
    description: str
    reversed: bool
    reversal_voucher_no: str | None
    created_at: datetime


@dataclass(frozen=True)
class SecuritiesOverviewView:
    """Consolidated securities & broker-account workspace snapshot for one year."""

    company_id: int
    year: int
    as_of: date
    broker_accounts: list[BrokerAccountBalanceView]
    gl_reconciliation: list[SecurityGlReconciliationView]
    year_fritaksmetoden: FritaksmetodenSummary
    recent_transfers: list[AccountTransferView]


# --- Pure validation helpers ------------------------------------------------------


def _numbered_lines(lines: list[TransactionLine]) -> list[TransactionLine]:
    for idx, line in enumerate(lines, start=1):
        line.record_id = str(idx)
    return lines


def _money(value: Decimal, label: str, *, signed: bool = False) -> Decimal:
    if not value.is_finite():
        raise InvalidOwnedSecurityError(f"{label} må være et gyldig tall")
    if value == ZERO:
        return ZERO
    if abs(value) > MAX_MONEY:
        raise InvalidOwnedSecurityError("beløpet er for stort")
    if value != value.quantize(_CENT):
        raise InvalidOwnedSecurityError(f"{label} kan ikke ha brøkdeler av et øre")
    if not signed and value < ZERO:
        raise InvalidOwnedSecurityError(f"{label} kan ikke være negativ")
    return value.quantize(_CENT)


def _positive_money(value: Decimal, label: str) -> Decimal:
    amount = _money(value, label, signed=False)
    if amount <= ZERO:
        raise InvalidOwnedSecurityError(f"{label} må være større enn null")
    return amount


def _formue_money(value: Decimal, label: str) -> Decimal:
    if not value.is_finite():
        raise InvalidFormueValuationError(f"{label} må være et gyldig tall")
    if value == ZERO:
        return ZERO
    if abs(value) > MAX_MONEY:
        raise InvalidFormueValuationError("verdien er for stort")
    if value != value.quantize(_CENT):
        raise InvalidFormueValuationError(f"{label} kan ikke ha brøkdeler av et øre")
    if value < ZERO:
        raise InvalidFormueValuationError(f"{label} kan ikke være negativ")
    return value.quantize(_CENT)


def _check_qty(value: Decimal, *, positive: bool = False) -> Decimal:
    if not value.is_finite():
        raise InvalidOwnedSecurityError("antall andeler må være et gyldig tall")
    if value < _ZERO_QTY or (positive and value <= _ZERO_QTY):
        msg = (
            "antall andeler må være større enn null"
            if positive
            else "antall andeler kan ikke være negativt"
        )
        raise InvalidOwnedSecurityError(msg)
    if value == _ZERO_QTY:
        return _ZERO_QTY.quantize(_QTY_QUANT)
    if value > MAX_QTY:
        raise InvalidOwnedSecurityError("antallet er for stort")
    if value != value.quantize(_QTY_QUANT):
        raise InvalidOwnedSecurityError("antall andeler kan ha høyst 6 desimaler")
    return value.quantize(_QTY_QUANT)


def _check_explanation(explanation: str) -> str:
    _reject_control_chars(explanation, multiline=True)
    cleaned = explanation.strip()
    if len(cleaned) < MIN_EXPLANATION:
        raise InvalidOwnedSecurityError(
            f"reversering krever en skriftlig begrunnelse på minst {MIN_EXPLANATION} tegn"
        )
    if len(cleaned) > MAX_EXPLANATION:
        raise InvalidOwnedSecurityError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")
    return cleaned


def _clean_security_input(data: SecurityInput) -> SecurityInput:
    _reject_control_chars(data.security_type)
    _reject_control_chars(data.name)
    _reject_control_chars(data.orgnr)
    _reject_control_chars(data.isin)
    _reject_control_chars(data.country_code)
    _reject_control_chars(data.account_code)
    _reject_control_chars(data.broker_account_number)
    _reject_control_chars(data.note, multiline=True)
    try:
        sec_type = SecurityType(data.security_type).value
    except ValueError:
        raise InvalidOwnedSecurityError(f"ukjent verdipapirtype «{data.security_type}»") from None
    name = data.name.strip()
    if not name:
        raise InvalidOwnedSecurityError("verdipapiret må ha et navn")
    orgnr = re.sub(r"\s+", "", data.orgnr or "") or None
    if orgnr is not None and not _ORGNR_RE.match(orgnr):
        raise InvalidOwnedSecurityError("organisasjonsnummer må bestå av 9 sifre")
    isin = re.sub(r"\s+", "", (data.isin or "").upper()) or None
    if isin is not None and not _ISIN_RE.match(isin):
        raise InvalidOwnedSecurityError("ISIN må bestå av 6 til 32 bokstaver og sifre")
    country_code = (data.country_code or "NO").strip().upper()
    if not _COUNTRY_RE.match(country_code):
        raise InvalidOwnedSecurityError("landkode må være en to-bokstavers ISO-kode (f.eks. NO)")
    quantity = _check_qty(data.quantity, positive=False)
    acquisition_cost = _money(data.acquisition_cost, "kostpris")
    book_value_adjustment = _money(data.book_value_adjustment, "verdiendring", signed=True)
    if acquisition_cost + book_value_adjustment < ZERO:
        raise InvalidOwnedSecurityError(
            "bokført verdi (kostpris + verdiendring) kan ikke være negativ"
        )
    if acquisition_cost + book_value_adjustment > MAX_MONEY:
        raise InvalidOwnedSecurityError("beløpet er for stort")
    realized_gain_loss = _money(data.realized_gain_loss, "realisert gevinst/tap", signed=True)
    dividends_received = _money(data.dividends_received, "mottatt utbytte")
    account_code = (data.account_code or LONG_TERM_SHARES_ACCOUNT).strip()
    if not account_code or len(account_code) > 32:
        raise InvalidOwnedSecurityError("oppgi en gyldig regnskapskonto (f.eks. 1350 eller 1810)")
    broker_acct = (data.broker_account_number or "").strip()[:32] or None
    if (
        data.acquired_on is not None
        and data.disposed_on is not None
        and data.disposed_on < data.acquired_on
    ):
        raise InvalidOwnedSecurityError("realisasjonsdato kan ikke være før anskaffelsesdato")
    if data.fritaksmetoden_eligible and sec_type in {
        SecurityType.RENTEFOND.value,
        SecurityType.OBLIGASJON.value,
    }:
        raise InvalidOwnedSecurityError(
            "rentefond og obligasjoner omfattes ikke av fritaksmetoden (skatteloven § 2-38)"
        )
    note = (data.note or "").strip()[:1000] or None
    return SecurityInput(
        security_type=sec_type,
        name=name[:255],
        orgnr=orgnr,
        isin=isin,
        country_code=country_code,
        quantity=quantity,
        acquisition_cost=acquisition_cost,
        account_code=account_code,
        broker_account_number=broker_acct,
        book_value_adjustment=book_value_adjustment,
        fritaksmetoden_eligible=bool(data.fritaksmetoden_eligible),
        acquired_on=data.acquired_on,
        disposed_on=data.disposed_on,
        realized_gain_loss=realized_gain_loss,
        dividends_received=dividends_received,
        note=note,
    )


def _clean_valuation_input(data: FormueValuationInput) -> FormueValuationInput:
    _reject_control_chars(data.asset_kind, error=InvalidFormueValuationError)
    _reject_control_chars(data.label, error=InvalidFormueValuationError)
    _reject_control_chars(data.kommune_nr, error=InvalidFormueValuationError)
    _reject_control_chars(data.gnr_bnr, error=InvalidFormueValuationError)
    _reject_control_chars(data.note, multiline=True, error=InvalidFormueValuationError)
    if not 2000 <= data.tax_year <= 2100:
        raise InvalidFormueValuationError("inntektsår må være mellom 2000 og 2100")
    try:
        kind = FormueAssetKind(data.asset_kind).value
    except ValueError:
        raise InvalidFormueValuationError(f"ukjent eiendelstype «{data.asset_kind}»") from None
    label = data.label.strip()
    if not label:
        raise InvalidFormueValuationError("formuesverdien må ha en beskrivelse")
    kommune_nr = re.sub(r"\s+", "", data.kommune_nr or "") or None
    if kommune_nr is not None and not _KOMMUNE_RE.match(kommune_nr):
        raise InvalidFormueValuationError("kommunenummer må bestå av 4 sifre")
    gnr_bnr = (data.gnr_bnr or "").strip()[:64] or None
    book_value = _formue_money(data.book_value, "bokført verdi")
    formue_value = _formue_money(data.formue_value, "skattemessig formuesverdi")
    note = (data.note or "").strip()[:1000] or None
    return FormueValuationInput(
        tax_year=data.tax_year,
        asset_kind=kind,
        label=label[:255],
        formue_value=formue_value,
        book_value=book_value,
        security_id=data.security_id,
        fixed_asset_id=data.fixed_asset_id,
        kommune_nr=kommune_nr,
        gnr_bnr=gnr_bnr,
        note=note,
    )


# --- Ledger journal & account helpers --------------------------------------------


async def _verd_journal(db: AsyncSession, company: Company) -> Journal:
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == VERDIPAPIR_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=VERDIPAPIR_JOURNAL_ID,
            description=VERDIPAPIR_JOURNAL_DESCRIPTION,
            journal_type=VERDIPAPIR_JOURNAL_TYPE,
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
        raise AccountNotFoundError(
            f"kontoplanen har ingen bank- eller meglerkonto {number}. "
            "Legg til kontoen som megler- eller bankkonto først"
        )
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {number} er deaktivert. Aktiver den i kontoplanen, eller bruk 1920"
        )
    if not kontoplan.counts_as_bank(account):
        raise InvalidOwnedSecurityError(
            f"konto {number} er ikke en bank- eller meglerkonto (bruk 1920, 1900 eller en "
            "konto merket som bankkonto i kontoplanen, for eksempel 1960)"
        )
    return account


async def _resolve_security_asset_account(
    db: AsyncSession, *, company: Company, account_code: str
) -> Account:
    _reject_control_chars(account_code)
    cleaned = (account_code or LONG_TERM_SHARES_ACCOUNT).strip()
    if cleaned in VERDIPAPIR_ACCOUNTS_BY_NUMBER and cleaned in KNOWN_SECURITY_ASSET_ACCOUNTS:
        return await _ensure_known_active_account(db, company=company, number=cleaned)
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if account is None:
        raise AccountNotFoundError(
            f"kontoplanen har ingen verdipapirkonto {cleaned}. "
            "Opprett kontoen under Kontoplan, eller bruk 1350 eller 1810"
        )
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før du bokfører"
        )
    if account.account_type is not AccountType.EIENDEL:
        raise InvalidOwnedSecurityError(
            f"konto {cleaned} ({account.description}) er ikke en eiendelskonto for verdipapirer"
        )
    if kontoplan.counts_as_bank(account):
        raise InvalidOwnedSecurityError(
            f"konto {cleaned} er en bankkonto og kan ikke brukes som balansekonto for verdipapir"
        )
    return account


async def _resolve_pnl_account(
    db: AsyncSession,
    *,
    company: Company,
    account_number: str,
    expected_type: AccountType,
) -> Account:
    _reject_control_chars(account_number)
    cleaned = account_number.strip()
    if cleaned in KNOWN_SECURITY_PNL_ACCOUNTS:
        return await _ensure_known_active_account(db, company=company, number=cleaned)
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if account is None:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {cleaned}")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før du bokfører"
        )
    if account.account_type is not expected_type:
        raise InvalidOwnedSecurityError(
            f"konto {cleaned} ({account.description}) har feil kontotype for denne posteringen"
        )
    return account
