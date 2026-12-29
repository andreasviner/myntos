"""Shared constants, views, validation, and DB helpers for corporate cards (firmakort)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.arsoppgjor.closing import CLOSING_ACCOUNTS
from myntos.domain.firmakort.errors import (
    CardTransactionNotFoundError,
    CorporateCardNotFoundError,
    InvalidCorporateCardError,
)
from myntos.domain.firmakort.models import (
    DEFAULT_CARD_LIABILITY_ACCOUNT,
    CardIssuer,
    CardTransaction,
    CardTxStatus,
    CorporateCard,
)
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InactiveAccountError,
    InvalidAmountError,
)
from myntos.domain.ledger.lookups import (
    MAX_EXPLANATION as MAX_EXPLANATION,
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
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ORE, ZERO
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.service.employees import (
    resolve_employee_id as _raw_resolve_employee_id,
)

KORT_JOURNAL_ID = "KORT"
KORT_JOURNAL_DESCRIPTION = "Firmakort"
KORT_JOURNAL_TYPE = "kort"
CARD_TX_VOUCHER_TYPE = "firmakort_kjop"
CARD_SETTLEMENT_VOUCHER_TYPE = "firmakort_oppgjor"
CARD_LIABILITY_DEFAULT_DESCRIPTION = "Kredittkortgjeld"

MAX_CARD_NAME = 120
MAX_HOLDER_NAME = 160
MIN_EXPLANATION = 10
_MAX_EXCHANGE_RATE = Decimal("99999999.999999")
_MAX_PG_INT32 = 2_147_483_647

# Deductible domestic input VAT codes + reverse-charge foreign service/goods codes + "0".
ALLOWED_CARD_TAX_CODES: frozenset[str] = frozenset(
    {NO_VAT_CODE, "1", "11", "12", "13", "81", "82", "83", "84", "85", "86", "87", "88", "89"}
)

_FORBIDDEN_EXPENSE_ACCOUNTS: frozenset[str] = (
    frozenset({INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT}) | CLOSING_ACCOUNTS
)


# --- Output views ---------------------------------------------------------------


@dataclass(frozen=True)
class CorporateCardView:
    """Hydrated corporate card with reconciliation counts and GL liability balance."""

    id: int
    company_id: int
    card_name: str
    last_four: str
    issuer: CardIssuer
    holder_name: str
    employee_id: int | None
    liability_account: str
    active: bool
    created_at: datetime
    unreconciled_count: int
    unreconciled_amount: Decimal
    missing_receipt_count: int
    missing_receipt_amount: Decimal
    total_transactions: int
    liability_balance: Decimal


@dataclass(frozen=True)
class CardTransactionView:
    """Hydrated corporate card transaction with card metadata and linked voucher number."""

    id: int
    company_id: int
    card_id: int
    card_name: str
    last_four: str
    holder_name: str
    liability_account: str
    tx_date: date
    merchant: str
    description: str
    amount: Decimal
    currency: str
    foreign_amount: Decimal | None
    status: CardTxStatus
    matched_transaction_pk: int | None
    voucher_no: str | None
    receipt_missing: bool
    created_at: datetime


@dataclass(frozen=True)
class CardImportResult:
    """Outcome of importing one CSV statement onto a corporate card."""

    card_id: int
    detected_issuer: CardIssuer
    imported_count: int
    skipped_duplicates: int
    warnings: tuple[str, ...]
    transactions: tuple[CardTransactionView, ...]


@dataclass(frozen=True)
class CardholderSummary:
    """Per-card / per-cardholder reconciliation & missing-receipt overview."""

    card_id: int
    card_name: str
    last_four: str
    issuer: CardIssuer
    holder_name: str
    employee_id: int | None
    liability_account: str
    active: bool
    unreconciled_count: int
    unreconciled_amount: Decimal
    missing_receipt_count: int
    missing_receipt_amount: Decimal
    matched_count: int
    booked_count: int
    liability_balance: Decimal


@dataclass(frozen=True)
class LiabilityAccountBalance:
    """Current GL credit-minus-debit balance for one card liability account."""

    account_number: str
    description: str
    balance: Decimal


@dataclass(frozen=True)
class FirmakortSummaryView:
    """Company-level corporate card summary and missing-receipt tracker."""

    company_id: int
    total_cards: int
    active_cards: int
    unreconciled_count: int
    unreconciled_amount: Decimal
    matched_count: int
    booked_count: int
    ignored_count: int
    missing_receipt_count: int
    missing_receipt_amount: Decimal
    total_liability_balance: Decimal
    liability_accounts: tuple[LiabilityAccountBalance, ...]
    cardholders: tuple[CardholderSummary, ...]


@dataclass(frozen=True)
class CardBookingResult:
    """Result of 1-click booking or reversing a corporate card transaction."""

    transaction: CardTransactionView
    voucher_id: int
    voucher_no: str
    journal: str


@dataclass(frozen=True)
class CardSettlementResult:
    """Result of booking a monthly corporate card settlement (Dr 2385 / Cr 1920)."""

    card_id: int
    voucher_id: int
    voucher_no: str
    journal: str
    settlement_date: date
    amount: Decimal
    liability_account: str
    bank_account: str
    remaining_liability_balance: Decimal


# --- Validation & DB helpers ----------------------------------------------------


def _reject_nul(*values: str | None) -> None:
    """Reject PostgreSQL-illegal NUL bytes in user-supplied text fields."""
    for value in values:
        if value is not None and "\x00" in value:
            raise InvalidCorporateCardError("feltet inneholder ugyldige tegn")


async def _resolve_employee_id(
    db: AsyncSession, company: Company, employee_id: int | None
) -> int | None:
    """Resolve optional ``employee_id`` with a PostgreSQL int32 safety guard."""
    if employee_id is None:
        return None
    if employee_id < 1 or employee_id > _MAX_PG_INT32:
        raise EmployeeNotFoundError("finner ikke den ansatte i dette selskapet")
    return await _raw_resolve_employee_id(db, company, employee_id)


def _clean_required(value: str, *, field: str, max_len: int) -> str:
    _reject_nul(value)
    cleaned = value.strip()
    if not cleaned:
        raise InvalidCorporateCardError(f"{field} må fylles ut")
    if len(cleaned) > max_len:
        raise InvalidCorporateCardError(f"{field} kan være høyst {max_len} tegn")
    return cleaned


def _clean_last_four(raw: str) -> str:
    _reject_nul(raw)
    digits = "".join(ch for ch in raw.strip() if ch.isascii() and ch.isdigit())
    if len(digits) != 4:
        raise InvalidCorporateCardError("siste fire siffer på kortet må bestå av nøyaktig 4 siffer")
    return digits


def _check_positive_money(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAmountError(f"{field} må være et gyldig desimaltall")
    if value <= ZERO:
        raise InvalidAmountError(f"{field} må være større enn null")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidAmountError("beløpet er for stort")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError(f"{field} kan ikke ha brøkdeler av et øre")
    return value.quantize(ORE)


def _check_exchange_rate(value: Decimal, *, field: str = "valutakurs") -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidCorporateCardError(f"{field} må være et gyldig desimaltall")
    if value <= ZERO:
        raise InvalidCorporateCardError(f"{field} må være større enn null")
    if value > _MAX_EXCHANGE_RATE:
        raise InvalidCorporateCardError("valutakursen er for høy")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -6:
        raise InvalidCorporateCardError(f"{field} kan ha høyst 6 desimaler")
    return value


async def _ensure_liability_account(
    db: AsyncSession,
    company: Company,
    accounts: dict[str, Account],
    account_number: str,
) -> Account:
    _reject_nul(account_number)
    cleaned = account_number.strip() or DEFAULT_CARD_LIABILITY_ACCOUNT
    if (
        len(cleaned) != 4
        or not cleaned.isascii()
        or not cleaned.isdigit()
        or not cleaned.startswith("2")
    ):
        raise InvalidCorporateCardError(
            "gjeldskonto for firmakort må være en firesifret gjeldskonto i klasse 2 "
            "(for eksempel 2385)"
        )
    existing = accounts.get(cleaned)
    if existing is None:
        if cleaned == DEFAULT_CARD_LIABILITY_ACCOUNT:
            existing = await kontoplan.ensure_seeded_account(
                db, company=company, number=DEFAULT_CARD_LIABILITY_ACCOUNT
            )
            accounts[cleaned] = existing
        else:
            raise AccountNotFoundError(
                f"kontoplanen har ingen konto {cleaned}. Bruk standardkonto 2385 eller opprett "
                "kontoen under Kontoplan først"
            )
    if not existing.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før bruk"
        )
    if existing.account_type is not AccountType.GJELD:
        raise InvalidCorporateCardError(f"konto {cleaned} er ikke en gjeldskonto")
    return existing


async def _kort_journal(db: AsyncSession, company: Company) -> Journal:
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == KORT_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=KORT_JOURNAL_ID,
            description=KORT_JOURNAL_DESCRIPTION,
            journal_type=KORT_JOURNAL_TYPE,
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


async def _liability_balances(
    db: AsyncSession, company: Company, account_numbers: Sequence[str]
) -> dict[str, tuple[str, Decimal]]:
    """Return ``account_number -> (description, credit - debit)`` for posted GL lines."""
    unique_nums = sorted({n for n in account_numbers if n})
    if not unique_nums:
        return {}
    acct_rows = list(
        await db.scalars(
            select(Account).where(
                Account.company_id == company.id, Account.account_number.in_(unique_nums)
            )
        )
    )
    by_id = {a.id: a for a in acct_rows}
    result: dict[str, tuple[str, Decimal]] = {
        a.account_number: (a.description, ZERO) for a in acct_rows
    }
    if not by_id:
        return result

    sums = await db.execute(
        select(
            TransactionLine.account_id,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            TransactionLine.account_id.in_(tuple(by_id)),
        )
        .group_by(TransactionLine.account_id)
    )
    for account_id, debit_raw, credit_raw in sums:
        acct = by_id[int(account_id)]
        bal = (Decimal(str(credit_raw)) - Decimal(str(debit_raw))).quantize(ORE)
        result[acct.account_number] = (acct.description, bal)
    return result


async def get_card_row(
    db: AsyncSession, *, company: Company, card_id: int, for_update: bool = False
) -> CorporateCard:
    """Load one corporate card strictly scoped to ``company.id`` or raise 404."""
    if card_id < 1 or card_id > _MAX_PG_INT32:
        raise CorporateCardNotFoundError("finner ikke firmakortet i dette selskapet")
    stmt = select(CorporateCard).where(
        CorporateCard.id == card_id, CorporateCard.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    card = await db.scalar(stmt)
    if card is None:
        raise CorporateCardNotFoundError("finner ikke firmakortet i dette selskapet")
    return card


async def get_transaction_row(
    db: AsyncSession, *, company: Company, tx_id: int, for_update: bool = False
) -> CardTransaction:
    """Load one corporate card transaction strictly scoped to ``company.id`` or raise 404.

    When ``for_update=True``, acquires ``CorporateCard FOR UPDATE`` before
    locking ``CardTransaction`` so every write path follows the canonical
    ``CorporateCard -> CardTransaction (ASC)`` lock order and cannot deadlock
    with or race ``update_card`` / ``delete_card`` / ``import_csv``.
    """
    if tx_id < 1 or tx_id > _MAX_PG_INT32:
        raise CardTransactionNotFoundError("finner ikke korttransaksjonen i dette selskapet")
    if for_update:
        card_id = await db.scalar(
            select(CardTransaction.card_id).where(
                CardTransaction.id == tx_id, CardTransaction.company_id == company.id
            )
        )
        if card_id is None:
            raise CardTransactionNotFoundError("finner ikke korttransaksjonen i dette selskapet")
        locked_card = await db.scalar(
            select(CorporateCard)
            .where(CorporateCard.id == card_id, CorporateCard.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_card is None:
            raise CardTransactionNotFoundError("finner ikke korttransaksjonen i dette selskapet")
    stmt = (
        select(CardTransaction)
        .options(selectinload(CardTransaction.card))
        .where(CardTransaction.id == tx_id, CardTransaction.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    tx = await db.scalar(stmt)
    if tx is None:
        raise CardTransactionNotFoundError("finner ikke korttransaksjonen i dette selskapet")
    return tx


async def _reversed_matched_tx_ids(
    db: AsyncSession, company: Company, rows: Sequence[CardTransaction]
) -> set[int]:
    """Return IDs of ``matchet`` card rows whose linked voucher has been reversed."""
    matched_pks = sorted(
        {
            int(row.matched_transaction_pk)
            for row in rows
            if row.status == CardTxStatus.MATCHET.value and row.matched_transaction_pk is not None
        }
    )
    if not matched_pks:
        return set()
    reversed_vouchers = {
        int(pk)
        for pk in await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.in_(matched_pks),
            )
        )
        if pk is not None
    }
    if not reversed_vouchers:
        return set()
    return {
        row.id
        for row in rows
        if row.status == CardTxStatus.MATCHET.value
        and row.matched_transaction_pk is not None
        and row.matched_transaction_pk in reversed_vouchers
    }


async def _is_matched_voucher_reversed(
    db: AsyncSession, company: Company, tx: CardTransaction
) -> bool:
    """True when ``tx`` is ``matchet`` to a voucher that has since been reversed."""
    return tx.id in await _reversed_matched_tx_ids(db, company, [tx])


async def _hydrate_transactions(
    db: AsyncSession, company: Company, rows: Sequence[CardTransaction]
) -> list[CardTransactionView]:
    if not rows:
        return []
    reversed_ids = await _reversed_matched_tx_ids(db, company, rows)
    voucher_map = await _voucher_numbers(
        db,
        company,
        [row.matched_transaction_pk for row in rows if row.id not in reversed_ids],
    )
    views: list[CardTransactionView] = []
    for row in rows:
        stale_match = row.id in reversed_ids
        effective_status = CardTxStatus.UAVSTEMT if stale_match else CardTxStatus(row.status)
        matched_pk = None if stale_match else row.matched_transaction_pk
        views.append(
            CardTransactionView(
                id=row.id,
                company_id=row.company_id,
                card_id=row.card_id,
                card_name=row.card.card_name,
                last_four=row.card.last_four,
                holder_name=row.card.holder_name,
                liability_account=row.card.liability_account,
                tx_date=row.tx_date,
                merchant=row.merchant,
                description=row.description,
                amount=row.amount,
                currency=row.currency,
                foreign_amount=row.foreign_amount,
                status=effective_status,
                matched_transaction_pk=matched_pk,
                voucher_no=voucher_map.get(matched_pk) if matched_pk is not None else None,
                receipt_missing=row.receipt_missing,
                created_at=row.created_at,
            )
        )
    return views


__all__ = [
    "ALLOWED_CARD_TAX_CODES",
    "CARD_LIABILITY_DEFAULT_DESCRIPTION",
    "CARD_SETTLEMENT_VOUCHER_TYPE",
    "CARD_TX_VOUCHER_TYPE",
    "KORT_JOURNAL_DESCRIPTION",
    "KORT_JOURNAL_ID",
    "KORT_JOURNAL_TYPE",
    "MAX_CARD_NAME",
    "MAX_EXPLANATION",
    "MAX_HOLDER_NAME",
    "MIN_EXPLANATION",
    "_FORBIDDEN_EXPENSE_ACCOUNTS",
    "CardBookingResult",
    "CardImportResult",
    "CardSettlementResult",
    "CardTransactionView",
    "CardholderSummary",
    "CorporateCardView",
    "FirmakortSummaryView",
    "LiabilityAccountBalance",
    "_check_exchange_rate",
    "_check_positive_money",
    "_clean_last_four",
    "_clean_required",
    "_ensure_liability_account",
    "_hydrate_transactions",
    "_is_matched_voucher_reversed",
    "_kort_journal",
    "_liability_balances",
    "_reject_nul",
    "_resolve_employee_id",
    "_reversed_matched_tx_ids",
    "_voucher_numbers",
    "_write_explanation",
    "get_card_row",
    "get_transaction_row",
]
