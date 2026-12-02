"""Business logic for corporate credit cards & expense card reconciliation (firmakort).

Accounting model (NS 4102):
- Each corporate card points to a short-term liability account (default
  ``2385 Kredittkortgjeld``, auto-seeded on first use with verified Skatteetaten
  grouping ``kortsiktigGjeld/2380``).
- Direct booking of a positive card charge debits the chosen expense/asset
  account (splitting net + ``2710 Inngående mva`` when VAT-registered with
  codes ``1``, ``11``, ``12``, ``13``, or posting reverse-charge ``2700``/``2710``
  for foreign digital services ``86``-``89``) and credits ``2385``.
- Direct booking of a negative card refund reverses the direction: debits
  ``2385`` and credits the expense account (and VAT accounts if applicable).
- Monthly card-statement settlement posts VAT-free Debit ``2385 Kredittkortgjeld``
  / Credit ``1920 Bankinnskudd`` (or a chosen bank account).
- All vouchers land in journal ``KORT`` (``Firmakort``), respect closed financial
  years and monthly period locks via ``ledger_service.ensure_financial_year``,
  and are reversed only via ``posting.build_reversal`` with a written reason
  (bokføringsforskriften § 5-12).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.arsoppgjor.closing import CLOSING_ACCOUNTS
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.firmakort import parsers
from myntos.domain.firmakort.errors import (
    CardTransactionNotFoundError,
    CardTransactionStateError,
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
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    ChartIncompleteError,
    InactiveAccountError,
    InvalidAmountError,
    TaxCodeNotAllowedError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee

KORT_JOURNAL_ID = "KORT"
KORT_JOURNAL_DESCRIPTION = "Firmakort"
KORT_JOURNAL_TYPE = "kort"
CARD_TX_VOUCHER_TYPE = "firmakort_kjop"
CARD_SETTLEMENT_VOUCHER_TYPE = "firmakort_oppgjor"
CARD_LIABILITY_DEFAULT_DESCRIPTION = "Kredittkortgjeld"

MAX_CARD_NAME = 120
MAX_HOLDER_NAME = 160
MAX_DESCRIPTION = 500
MIN_EXPLANATION = 10
MAX_EXPLANATION = 4000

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


# --- Validation helpers ---------------------------------------------------------


def _clean_required(value: str, *, field: str, max_len: int) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise InvalidCorporateCardError(f"{field} må fylles ut")
    if len(cleaned) > max_len:
        raise InvalidCorporateCardError(f"{field} kan være høyst {max_len} tegn")
    return cleaned


def _clean_last_four(raw: str) -> str:
    digits = "".join(ch for ch in raw.strip() if ch.isdigit())
    if len(digits) != 4:
        raise InvalidCorporateCardError("siste fire siffer på kortet må bestå av nøyaktig 4 siffer")
    return digits


def _check_positive_money(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAmountError(f"{field} må være et gyldig desimaltall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError(f"{field} kan ikke ha brøkdeler av et øre")
    if value <= ZERO:
        raise InvalidAmountError(f"{field} må være større enn null")
    return value.quantize(ORE)


async def _company_accounts(db: AsyncSession, company: Company) -> dict[str, Account]:
    rows = await db.scalars(select(Account).where(Account.company_id == company.id))
    return {account.account_number: account for account in rows}


async def _ensure_liability_account(
    db: AsyncSession,
    company: Company,
    accounts: dict[str, Account],
    account_number: str,
) -> Account:
    cleaned = account_number.strip() or DEFAULT_CARD_LIABILITY_ACCOUNT
    if len(cleaned) != 4 or not cleaned.isdigit() or not cleaned.startswith("2"):
        raise InvalidCorporateCardError(
            "gjeldskonto for firmakort må være en firesifret gjeldskonto i klasse 2 "
            "(for eksempel 2385)"
        )
    existing = accounts.get(cleaned)
    if existing is None:
        if cleaned == DEFAULT_CARD_LIABILITY_ACCOUNT:
            existing = await kontoplan.create_account(
                db,
                company=company,
                number=DEFAULT_CARD_LIABILITY_ACCOUNT,
                description=CARD_LIABILITY_DEFAULT_DESCRIPTION,
                account_type=AccountType.GJELD,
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


async def _resolve_employee_id(
    db: AsyncSession, company: Company, employee_id: int | None
) -> int | None:
    if employee_id is None:
        return None
    found = await db.scalar(
        select(Employee.id).where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if found is None:
        raise EmployeeNotFoundError("finner ikke den ansatte i dette selskapet")
    return int(found)


async def _kort_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == KORT_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=KORT_JOURNAL_ID,
            description=KORT_JOURNAL_DESCRIPTION,
            journal_type=KORT_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _write_explanation(
    db: AsyncSession, company: Company, transaction: Transaction, text: str
) -> None:
    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=transaction.id,
            text=text[:MAX_EXPLANATION],
        )
    )
    await db.flush()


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


async def _voucher_numbers(
    db: AsyncSession, company: Company, pks: Sequence[int | None]
) -> dict[int, str]:
    ids = sorted({pk for pk in pks if pk is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(Transaction.id, Transaction.transaction_id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company.id, Transaction.id.in_(ids))
    )
    return {int(row[0]): str(row[1]) for row in rows}


# --- Card CRUD ------------------------------------------------------------------


async def get_card_row(
    db: AsyncSession, *, company: Company, card_id: int, for_update: bool = False
) -> CorporateCard:
    """Load one corporate card strictly scoped to ``company.id`` or raise 404."""
    stmt = select(CorporateCard).where(
        CorporateCard.id == card_id, CorporateCard.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update()
    card = await db.scalar(stmt)
    if card is None:
        raise CorporateCardNotFoundError("finner ikke firmakortet i dette selskapet")
    return card


async def get_transaction_row(
    db: AsyncSession, *, company: Company, tx_id: int, for_update: bool = False
) -> CardTransaction:
    """Load one corporate card transaction strictly scoped to ``company.id`` or raise 404."""
    stmt = (
        select(CardTransaction)
        .options(selectinload(CardTransaction.card))
        .where(CardTransaction.id == tx_id, CardTransaction.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    tx = await db.scalar(stmt)
    if tx is None:
        raise CardTransactionNotFoundError("finner ikke korttransaksjonen i dette selskapet")
    return tx


async def list_cards(
    db: AsyncSession, *, company: Company, active_only: bool = False
) -> list[CorporateCardView]:
    """List every corporate card belonging to ``company`` with reconciliation totals."""
    stmt = select(CorporateCard).where(CorporateCard.company_id == company.id)
    if active_only:
        stmt = stmt.where(CorporateCard.active.is_(True))
    cards = list(await db.scalars(stmt.order_by(CorporateCard.active.desc(), CorporateCard.id)))
    if not cards:
        return []

    card_ids = [c.id for c in cards]
    tx_rows = list(
        await db.scalars(
            select(CardTransaction).where(
                CardTransaction.company_id == company.id,
                CardTransaction.card_id.in_(card_ids),
            )
        )
    )
    by_card: dict[int, list[CardTransaction]] = defaultdict(list)
    for tx in tx_rows:
        by_card[tx.card_id].append(tx)

    balances = await _liability_balances(db, company, [c.liability_account for c in cards])

    views: list[CorporateCardView] = []
    for card in cards:
        txs = by_card.get(card.id, [])
        unrec = [t for t in txs if t.status == CardTxStatus.UAVSTEMT.value]
        missing = [t for t in txs if t.receipt_missing and t.status != CardTxStatus.IGNORERT.value]
        _, liab_bal = balances.get(card.liability_account, (card.liability_account, ZERO))
        views.append(
            CorporateCardView(
                id=card.id,
                company_id=card.company_id,
                card_name=card.card_name,
                last_four=card.last_four,
                issuer=CardIssuer(card.issuer),
                holder_name=card.holder_name,
                employee_id=card.employee_id,
                liability_account=card.liability_account,
                active=card.active,
                created_at=card.created_at,
                unreconciled_count=len(unrec),
                unreconciled_amount=sum((t.amount for t in unrec), start=ZERO).quantize(ORE),
                missing_receipt_count=len(missing),
                missing_receipt_amount=sum((t.amount for t in missing), start=ZERO).quantize(ORE),
                total_transactions=len(txs),
                liability_balance=liab_bal,
            )
        )
    return views


async def get_card_view(db: AsyncSession, *, company: Company, card_id: int) -> CorporateCardView:
    """Return one hydrated corporate card view or raise 404."""
    await get_card_row(db, company=company, card_id=card_id)
    for view in await list_cards(db, company=company):
        if view.id == card_id:
            return view
    raise CorporateCardNotFoundError("finner ikke firmakortet i dette selskapet")


async def create_card(
    db: AsyncSession,
    *,
    company: Company,
    card_name: str,
    last_four: str,
    issuer: CardIssuer = CardIssuer.ANNET,
    holder_name: str,
    employee_id: int | None = None,
    liability_account: str = DEFAULT_CARD_LIABILITY_ACCOUNT,
    active: bool = True,
    created_by_user_id: int | None = None,
) -> CorporateCardView:
    """Register a corporate credit or expense card for ``company``."""
    clean_name = _clean_required(card_name, field="kortnavn", max_len=MAX_CARD_NAME)
    clean_four = _clean_last_four(last_four)
    clean_holder = _clean_required(holder_name, field="kortholder", max_len=MAX_HOLDER_NAME)
    resolved_emp = await _resolve_employee_id(db, company, employee_id)

    accounts = await _company_accounts(db, company)
    liab_acct = await _ensure_liability_account(db, company, accounts, liability_account)

    card = CorporateCard(
        company_id=company.id,
        card_name=clean_name,
        last_four=clean_four,
        issuer=issuer.value,
        holder_name=clean_holder,
        employee_id=resolved_emp,
        liability_account=liab_acct.account_number,
        active=active,
        created_by_user_id=created_by_user_id,
    )
    db.add(card)
    await db.flush()
    return await get_card_view(db, company=company, card_id=card.id)


async def update_card(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int,
    card_name: str | None = None,
    last_four: str | None = None,
    issuer: CardIssuer | None = None,
    holder_name: str | None = None,
    employee_id: int | None = None,
    clear_employee_id: bool = False,
    liability_account: str | None = None,
    active: bool | None = None,
) -> CorporateCardView:
    """Update a corporate card's metadata, linked employee, liability account, or active flag."""
    card = await get_card_row(db, company=company, card_id=card_id)
    if card_name is not None:
        card.card_name = _clean_required(card_name, field="kortnavn", max_len=MAX_CARD_NAME)
    if last_four is not None:
        card.last_four = _clean_last_four(last_four)
    if issuer is not None:
        card.issuer = issuer.value
    if holder_name is not None:
        card.holder_name = _clean_required(holder_name, field="kortholder", max_len=MAX_HOLDER_NAME)
    if clear_employee_id:
        card.employee_id = None
    elif employee_id is not None:
        card.employee_id = await _resolve_employee_id(db, company, employee_id)
    if liability_account is not None:
        accounts = await _company_accounts(db, company)
        liab_acct = await _ensure_liability_account(db, company, accounts, liability_account)
        card.liability_account = liab_acct.account_number
    if active is not None:
        card.active = active
    await db.flush()
    return await get_card_view(db, company=company, card_id=card.id)


async def delete_card(db: AsyncSession, *, company: Company, card_id: int) -> None:
    """Delete a corporate card that has no matched or booked accounting history."""
    card = await get_card_row(db, company=company, card_id=card_id)
    linked_count = await db.scalar(
        select(func.count())
        .select_from(CardTransaction)
        .where(
            CardTransaction.company_id == company.id,
            CardTransaction.card_id == card.id,
            CardTransaction.status.in_((CardTxStatus.MATCHET.value, CardTxStatus.BOKFORT.value)),
        )
    )
    if linked_count:
        raise CardTransactionStateError(
            "kortet har bokførte eller matchede transaksjoner og kan ikke slettes. "
            "Deaktiver kortet i stedet for å bevare historikken"
        )
    await db.delete(card)
    await db.flush()


# --- Transaction hydration, import & filtering ----------------------------------


async def _hydrate_transactions(
    db: AsyncSession, company: Company, rows: Sequence[CardTransaction]
) -> list[CardTransactionView]:
    if not rows:
        return []
    voucher_map = await _voucher_numbers(db, company, [row.matched_transaction_pk for row in rows])
    return [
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
            status=CardTxStatus(row.status),
            matched_transaction_pk=row.matched_transaction_pk,
            voucher_no=(
                voucher_map.get(row.matched_transaction_pk)
                if row.matched_transaction_pk is not None
                else None
            ),
            receipt_missing=row.receipt_missing,
            created_at=row.created_at,
        )
        for row in rows
    ]


async def import_csv(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int,
    content: bytes,
    invert_signs: bool = False,
    created_by_user_id: int | None = None,
) -> CardImportResult:
    """Import a corporate card CSV statement with deterministic SHA-256 deduplication."""
    card = await get_card_row(db, company=company, card_id=card_id)
    parsed = parsers.parse_card_csv(content, invert_signs=invert_signs)

    incoming_hashes = [r.dedup_hash for r in parsed.rows]
    existing_hashes = set(
        await db.scalars(
            select(CardTransaction.dedup_hash).where(
                CardTransaction.company_id == company.id,
                CardTransaction.card_id == card.id,
                CardTransaction.dedup_hash.in_(incoming_hashes),
            )
        )
    )

    created_rows: list[CardTransaction] = []
    skipped = 0
    seen_in_batch: set[str] = set()
    for row in parsed.rows:
        if row.dedup_hash in existing_hashes or row.dedup_hash in seen_in_batch:
            skipped += 1
            continue
        seen_in_batch.add(row.dedup_hash)
        tx_row = CardTransaction(
            company_id=company.id,
            card_id=card.id,
            tx_date=row.tx_date,
            merchant=row.merchant,
            description=row.description,
            amount=row.amount,
            currency=row.currency,
            foreign_amount=row.foreign_amount,
            dedup_hash=row.dedup_hash,
            status=CardTxStatus.UAVSTEMT.value,
            matched_transaction_pk=None,
            receipt_missing=row.receipt_missing,
            created_by_user_id=created_by_user_id,
        )
        tx_row.card = card
        db.add(tx_row)
        created_rows.append(tx_row)

    await db.flush()
    hydrated = await _hydrate_transactions(db, company, created_rows)
    return CardImportResult(
        card_id=card.id,
        detected_issuer=parsed.detected_issuer,
        imported_count=len(created_rows),
        skipped_duplicates=skipped,
        warnings=parsed.warnings,
        transactions=tuple(hydrated),
    )


async def list_transactions(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int | None = None,
    status: CardTxStatus | None = None,
    mangler_kvittering: bool | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[CardTransactionView]:
    """List corporate card transactions for ``company`` with optional filters."""
    stmt = (
        select(CardTransaction)
        .options(selectinload(CardTransaction.card))
        .where(CardTransaction.company_id == company.id)
    )
    if card_id is not None:
        # Ensure card belongs to company (404 across companies)
        await get_card_row(db, company=company, card_id=card_id)
        stmt = stmt.where(CardTransaction.card_id == card_id)
    if status is not None:
        stmt = stmt.where(CardTransaction.status == status.value)
    if mangler_kvittering is True:
        stmt = stmt.where(
            CardTransaction.receipt_missing.is_(True),
            CardTransaction.status != CardTxStatus.IGNORERT.value,
        )
    elif mangler_kvittering is False:
        stmt = stmt.where(CardTransaction.receipt_missing.is_(False))
    if from_date is not None:
        stmt = stmt.where(CardTransaction.tx_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(CardTransaction.tx_date <= to_date)

    rows = list(
        await db.scalars(stmt.order_by(CardTransaction.tx_date.desc(), CardTransaction.id.desc()))
    )
    return await _hydrate_transactions(db, company, rows)


async def update_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    receipt_missing: bool | None = None,
    ignore: bool | None = None,
) -> CardTransactionView:
    """Toggle missing-receipt flag or mark an unreconciled card transaction ignored/unignored."""
    tx = await get_transaction_row(db, company=company, tx_id=tx_id)
    if receipt_missing is not None:
        tx.receipt_missing = receipt_missing
    if ignore is not None:
        if ignore:
            if tx.status != CardTxStatus.UAVSTEMT.value:
                raise CardTransactionStateError("bare uavstemte korttransaksjoner kan ignoreres")
            tx.status = CardTxStatus.IGNORERT.value
            tx.receipt_missing = False
        else:
            if tx.status != CardTxStatus.IGNORERT.value:
                raise CardTransactionStateError(
                    "bare ignorerte korttransaksjoner kan gjenåpnes som uavstemte"
                )
            tx.status = CardTxStatus.UAVSTEMT.value
    await db.flush()
    return (await _hydrate_transactions(db, company, [tx]))[0]


# --- Matching, 1-click booking, reversal & settlement ---------------------------


async def match_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    voucher_id: int,
    receipt_received: bool = True,
) -> CardTransactionView:
    """Match an unreconciled corporate card transaction to an existing posted voucher."""
    tx = await get_transaction_row(db, company=company, tx_id=tx_id)
    if tx.status != CardTxStatus.UAVSTEMT.value:
        raise CardTransactionStateError(
            "korttransaksjonen er allerede avstemt, bokført eller ignorert"
        )
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    if voucher.posted_at is None:
        raise CardTransactionStateError("bilaget er ikke bokført og kan ikke matches")

    tx.status = CardTxStatus.MATCHET.value
    tx.matched_transaction_pk = voucher.id
    if receipt_received:
        tx.receipt_missing = False
    await db.flush()
    return (await _hydrate_transactions(db, company, [tx]))[0]


async def unmatch_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
) -> CardTransactionView:
    """Undo a manual voucher match (``matchet`` -> ``uavstemt``). Booked vouchers must reverse."""
    tx = await get_transaction_row(db, company=company, tx_id=tx_id)
    if tx.status != CardTxStatus.MATCHET.value:
        raise CardTransactionStateError(
            "bare manuelt matchede korttransaksjoner kan avkobles. "
            "Bokførte bilag må reverseres med begrunnelse"
        )
    tx.status = CardTxStatus.UAVSTEMT.value
    tx.matched_transaction_pk = None
    await db.flush()
    return (await _hydrate_transactions(db, company, [tx]))[0]


async def _resolve_tax_code(db: AsyncSession, company: Company, code: str) -> TaxCode:
    tax = await db.scalar(
        select(TaxCode)
        .options(selectinload(TaxCode.rates))
        .where(TaxCode.company_id == company.id, TaxCode.code == code)
    )
    if tax is None:
        raise InvalidCorporateCardError(f"selskapet har ingen mva-kode {code}")
    return tax


async def book_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    expense_account: str,
    tax_code: str = NO_VAT_CODE,
    posting_date: date | None = None,
    description: str | None = None,
    receipt_received: bool = False,
    dimension_value_ids: Sequence[int] = (),
    user_id: int | None = None,
) -> CardBookingResult:
    """1-click book a corporate card transaction onto expense + VAT vs card liability account.

    - Positive ``tx.amount`` (purchase): Debit expense (+ Debit ``2710`` input
      VAT) / Credit ``card.liability_account`` (default ``2385``).
    - Negative ``tx.amount`` (refund): Debit ``card.liability_account`` / Credit
      expense (+ Credit ``2710`` input VAT).
    - Reverse-charge codes (``86``-``89``, ``81``-``85``): full amount booked as
      cost, with self-assessed VAT posted to ``2700`` (and ``2710`` when
      deductible, or added to expense when non-deductible).
    """
    tx = await get_transaction_row(db, company=company, tx_id=tx_id, for_update=True)
    if tx.status != CardTxStatus.UAVSTEMT.value:
        raise CardTransactionStateError("bare uavstemte korttransaksjoner kan bokføres direkte")

    book_date = posting_date or tx.tx_date
    financial_year = await ledger_service.ensure_financial_year(
        db, company, book_date.year, on=book_date
    )

    accounts = await _company_accounts(db, company)
    liab_acct = await _ensure_liability_account(db, company, accounts, tx.card.liability_account)

    exp_no = expense_account.strip()
    if exp_no in _FORBIDDEN_EXPENSE_ACCOUNTS or exp_no == liab_acct.account_number:
        raise InvalidCorporateCardError(
            f"konto {exp_no} kan ikke brukes som kostnads-/eiendelskonto ved kortbokføring"
        )
    exp_acct = accounts.get(exp_no)
    if exp_acct is None:
        raise AccountNotFoundError(
            f"kontoplanen har ingen konto {exp_no}. Opprett kontoen under Kontoplan eller "
            "velg en eksisterende kostnadskonto"
        )
    if not exp_acct.is_active:
        raise InactiveAccountError(
            f"konto {exp_no} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    if exp_acct.account_type not in (AccountType.KOSTNAD, AccountType.EIENDEL):
        raise InvalidCorporateCardError(
            f"konto {exp_no} må være en kostnads- eller eiendelskonto (klasse 1 eller 4-8)"
        )

    code = (tax_code or NO_VAT_CODE).strip() or NO_VAT_CODE
    if code not in ALLOWED_CARD_TAX_CODES:
        raise InvalidCorporateCardError(
            f"mva-kode {code} kan ikke brukes ved kortbokføring. "
            "Bruk 0 (ingen mva), 1 (25 %), 11 (15 %), 12 (11,11 %), 13 (12 %) eller "
            "86-89 for kjøp av tjenester fra utlandet"
        )

    if code != NO_VAT_CODE and not vatstatus.registered_on(company, book_date):
        raise TaxCodeNotAllowedError(
            f"selskapet var ikke mva-registrert {book_date.isoformat()}, så mva-kode {code} "
            "kan ikke brukes. Bruk mva-kode 0."
        )

    dim_values = await dimension_service.resolve(
        db, company=company, value_ids=tuple(dimension_value_ids)
    )

    gross = abs(tx.amount).quantize(ORE)
    is_refund = tx.amount < ZERO
    line_desc = (description or "").strip()[:255] or f"{tx.merchant} ({tx.card.card_name})"[:255]

    lines: list[TransactionLine] = []
    seed = TAX_CODES_BY_CODE.get(code)
    is_reverse_charge = seed is not None and seed.reverse_charge

    if code == NO_VAT_CODE:
        basis_line = TransactionLine(
            account=exp_acct,
            description=line_desc,
            debit=ZERO if is_refund else gross,
            credit=gross if is_refund else ZERO,
        )
        if dim_values:
            dimension_service.allocate(basis_line, dim_values)
        lines.append(basis_line)
    elif is_reverse_charge:
        tax = await _resolve_tax_code(db, company, code)
        rate = posting.rate_on(tax, book_date)
        vat = posting.quantize_money(gross * rate)
        basis_line = TransactionLine(
            account=exp_acct,
            description=line_desc,
            debit=ZERO if is_refund else gross,
            credit=gross if is_refund else ZERO,
        )
        posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=gross, amount=vat)
        if dim_values:
            dimension_service.allocate(basis_line, dim_values)
        lines.append(basis_line)
        if vat > ZERO:
            if OUTPUT_VAT_ACCOUNT not in accounts:
                raise ChartIncompleteError(
                    f"kontoplanen mangler konto {OUTPUT_VAT_ACCOUNT} for utgående mva"
                )
            out_vat_acct = accounts[OUTPUT_VAT_ACCOUNT]
            lines.append(
                TransactionLine(
                    account=out_vat_acct,
                    description=f"Beregnet mva tjenestekjøp utland, kode {code}"[:255],
                    debit=vat if is_refund else ZERO,
                    credit=ZERO if is_refund else vat,
                )
            )
            if seed is not None and seed.deductible:
                if INPUT_VAT_ACCOUNT not in accounts:
                    raise ChartIncompleteError(
                        f"kontoplanen mangler konto {INPUT_VAT_ACCOUNT} for inngående mva"
                    )
                in_vat_acct = accounts[INPUT_VAT_ACCOUNT]
                lines.append(
                    TransactionLine(
                        account=in_vat_acct,
                        description=f"Fradrag mva tjenestekjøp utland, kode {code}"[:255],
                        debit=ZERO if is_refund else vat,
                        credit=vat if is_refund else ZERO,
                    )
                )
            else:
                non_ded_line = TransactionLine(
                    account=exp_acct,
                    description=f"Ikke fradragsberettiget mva utland, kode {code}"[:255],
                    debit=ZERO if is_refund else vat,
                    credit=vat if is_refund else ZERO,
                )
                if dim_values:
                    dimension_service.allocate(non_ded_line, dim_values)
                lines.append(non_ded_line)
    else:
        tax = await _resolve_tax_code(db, company, code)
        rate = posting.rate_on(tax, book_date)
        net, vat = posting.split_gross(gross, rate)
        if net == ZERO:
            net, vat = gross, ZERO
        basis_line = TransactionLine(
            account=exp_acct,
            description=line_desc,
            debit=ZERO if is_refund else net,
            credit=net if is_refund else ZERO,
        )
        posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=net, amount=vat)
        if dim_values:
            dimension_service.allocate(basis_line, dim_values)
        lines.append(basis_line)
        if vat > ZERO:
            if INPUT_VAT_ACCOUNT not in accounts:
                raise ChartIncompleteError(
                    f"kontoplanen mangler konto {INPUT_VAT_ACCOUNT} for inngående mva"
                )
            in_vat_acct = accounts[INPUT_VAT_ACCOUNT]
            lines.append(
                TransactionLine(
                    account=in_vat_acct,
                    description=f"Inngående mva kode {code} ({tx.merchant})"[:255],
                    debit=ZERO if is_refund else vat,
                    credit=vat if is_refund else ZERO,
                )
            )

    lines.append(
        TransactionLine(
            account=liab_acct,
            description=(f"Firmakort {tx.card.card_name} (*{tx.card.last_four}): {tx.merchant}")[
                :255
            ],
            debit=gross if is_refund else ZERO,
            credit=ZERO if is_refund else gross,
        )
    )

    for idx, line in enumerate(lines, start=1):
        line.record_id = str(idx)

    journal = await _kort_journal(db, company)
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=book_date.month,
        transaction_date=book_date,
        gl_posting_date=book_date,
        description=line_desc,
        voucher_type=CARD_TX_VOUCHER_TYPE,
        source_document_id=f"KORT-{tx.card_id}-{tx.id}",
        created_by_user_id=user_id,
    )
    voucher.lines = lines
    posting.post(voucher)
    db.add(voucher)
    await db.flush()

    fx_note = (
        f" (originalbeløp {tx.foreign_amount:.2f} {tx.currency})"
        if tx.foreign_amount is not None and tx.currency != "NOK"
        else ""
    )
    await _write_explanation(
        db,
        company,
        voucher,
        f"Firmakorttransaksjon {tx.tx_date.isoformat()} på {tx.card.card_name} "
        f"(*{tx.card.last_four}, {tx.card.holder_name}): {tx.merchant}, "
        f"{tx.amount:.2f} NOK{fx_note}. Motkonto {liab_acct.account_number}.",
    )

    tx.status = CardTxStatus.BOKFORT.value
    tx.matched_transaction_pk = voucher.id
    if receipt_received:
        tx.receipt_missing = False
    await db.flush()

    hydrated = (await _hydrate_transactions(db, company, [tx]))[0]
    return CardBookingResult(
        transaction=hydrated,
        voucher_id=voucher.id,
        voucher_no=voucher.transaction_id,
        journal=KORT_JOURNAL_ID,
    )


async def reverse_booked_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    explanation: str,
    user_id: int | None = None,
) -> CardBookingResult:
    """Reverse a directly booked corporate card voucher via ``posting.build_reversal``.

    Checks period lock / closed financial year on the original voucher's date
    before posting the immutable mirror reversal voucher, records the written
    reason (bokføringsforskriften § 5-12), and returns the card transaction to
    ``uavstemt`` so it can be re-booked or matched cleanly.
    """
    reason = explanation.strip()
    if len(reason) < MIN_EXPLANATION:
        raise InvalidCorporateCardError(
            f"begrunnelsen for reversering må være minst {MIN_EXPLANATION} tegn "
            "(bokføringsforskriften § 5-12)"
        )
    if len(reason) > MAX_EXPLANATION:
        raise InvalidCorporateCardError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")

    tx = await get_transaction_row(db, company=company, tx_id=tx_id, for_update=True)
    if tx.status != CardTxStatus.BOKFORT.value or tx.matched_transaction_pk is None:
        raise CardTransactionStateError("bare bokførte korttransaksjoner kan reverseres her")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=tx.matched_transaction_pk
    )
    await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )

    reversal_no = await ledger_service._next_voucher_number(
        db, original.journal_id, original.financial_year
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=reversal_no,
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=original.financial_year,
        description=f"Reversering av {original.transaction_id}: {reason[:180]}"[:255],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()
    await _write_explanation(db, company, reversal, reason)

    tx.status = CardTxStatus.UAVSTEMT.value
    tx.matched_transaction_pk = None
    await db.flush()

    hydrated = (await _hydrate_transactions(db, company, [tx]))[0]
    return CardBookingResult(
        transaction=hydrated,
        voucher_id=reversal.id,
        voucher_no=reversal.transaction_id,
        journal=KORT_JOURNAL_ID,
    )


async def settle_card(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int,
    amount: Decimal,
    settlement_date: date,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    bank_account_number: str | None = None,
    description: str | None = None,
    user_id: int | None = None,
) -> CardSettlementResult:
    """Book a monthly corporate card statement payment: Dr 2385 / Cr 1920."""
    card = await get_card_row(db, company=company, card_id=card_id, for_update=True)
    pay_amount = _check_positive_money(amount, field="oppgjørsbeløp")

    financial_year = await ledger_service.ensure_financial_year(
        db, company, settlement_date.year, on=settlement_date
    )
    accounts = await _company_accounts(db, company)
    liab_acct = await _ensure_liability_account(db, company, accounts, card.liability_account)

    target_bank_no = (bank_account_number or "").strip() or payment_method.account_number
    if not target_bank_no:
        target_bank_no = BANK_ACCOUNT
    bank_acct = accounts.get(target_bank_no)
    if bank_acct is None:
        raise AccountNotFoundError(f"kontoplanen har ingen bankkonto {target_bank_no}")
    if not bank_acct.is_active:
        raise InactiveAccountError(f"bankkonto {target_bank_no} er deaktivert")
    if not kontoplan.counts_as_bank(bank_acct):
        raise InvalidCorporateCardError(
            f"konto {target_bank_no} er ikke merket som bank- eller kontantkonto"
        )

    desc = (description or "").strip()[:255] or (
        f"Kortoppgjør {card.card_name} (*{card.last_four}) {settlement_date.isoformat()}"
    )[:255]

    journal = await _kort_journal(db, company)
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=settlement_date.month,
        transaction_date=settlement_date,
        gl_posting_date=settlement_date,
        description=desc,
        voucher_type=CARD_SETTLEMENT_VOUCHER_TYPE,
        source_document_id=f"KORT-OPPGJOR-{card.id}-{settlement_date.isoformat()}",
        created_by_user_id=user_id,
    )
    voucher.lines = [
        TransactionLine(
            record_id="1",
            account=liab_acct,
            description=desc,
            debit=pay_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=bank_acct,
            description=desc,
            debit=ZERO,
            credit=pay_amount,
        ),
    ]
    posting.post(voucher)
    db.add(voucher)
    await db.flush()
    await _write_explanation(
        db,
        company,
        voucher,
        f"Betaling av firmakortfaktura for {card.card_name} (*{card.last_four}, "
        f"{card.holder_name}): Debet {liab_acct.account_number} / Kredit "
        f"{bank_acct.account_number}, beløp {pay_amount:.2f} kr.",
    )

    balances = await _liability_balances(db, company, [liab_acct.account_number])
    _, remaining = balances.get(liab_acct.account_number, (liab_acct.description, ZERO))
    return CardSettlementResult(
        card_id=card.id,
        voucher_id=voucher.id,
        voucher_no=voucher.transaction_id,
        journal=KORT_JOURNAL_ID,
        settlement_date=settlement_date,
        amount=pay_amount,
        liability_account=liab_acct.account_number,
        bank_account=bank_acct.account_number,
        remaining_liability_balance=remaining,
    )


# --- Summary & Missing Receipt Tracker ------------------------------------------


async def get_summary(db: AsyncSession, *, company: Company) -> FirmakortSummaryView:
    """Return company-wide corporate card reconciliation KPIs & per-cardholder receipt tracker."""
    cards = list(
        await db.scalars(
            select(CorporateCard)
            .where(CorporateCard.company_id == company.id)
            .order_by(CorporateCard.active.desc(), CorporateCard.id)
        )
    )
    txs = list(
        await db.scalars(select(CardTransaction).where(CardTransaction.company_id == company.id))
    )
    by_card: dict[int, list[CardTransaction]] = defaultdict(list)
    for tx in txs:
        by_card[tx.card_id].append(tx)

    liab_nums = sorted({c.liability_account for c in cards})
    balances = await _liability_balances(db, company, liab_nums)

    unrec_count = 0
    unrec_amount = ZERO
    matched_count = 0
    booked_count = 0
    ignored_count = 0
    missing_count = 0
    missing_amount = ZERO

    for tx in txs:
        if tx.status == CardTxStatus.UAVSTEMT.value:
            unrec_count += 1
            unrec_amount += tx.amount
        elif tx.status == CardTxStatus.MATCHET.value:
            matched_count += 1
        elif tx.status == CardTxStatus.BOKFORT.value:
            booked_count += 1
        elif tx.status == CardTxStatus.IGNORERT.value:
            ignored_count += 1
        if tx.receipt_missing and tx.status != CardTxStatus.IGNORERT.value:
            missing_count += 1
            missing_amount += tx.amount

    cardholders: list[CardholderSummary] = []
    for card in cards:
        ctxs = by_card.get(card.id, [])
        c_unrec = [t for t in ctxs if t.status == CardTxStatus.UAVSTEMT.value]
        c_missing = [
            t for t in ctxs if t.receipt_missing and t.status != CardTxStatus.IGNORERT.value
        ]
        c_matched = sum(1 for t in ctxs if t.status == CardTxStatus.MATCHET.value)
        c_booked = sum(1 for t in ctxs if t.status == CardTxStatus.BOKFORT.value)
        _, liab_bal = balances.get(card.liability_account, (card.liability_account, ZERO))
        cardholders.append(
            CardholderSummary(
                card_id=card.id,
                card_name=card.card_name,
                last_four=card.last_four,
                issuer=CardIssuer(card.issuer),
                holder_name=card.holder_name,
                employee_id=card.employee_id,
                liability_account=card.liability_account,
                active=card.active,
                unreconciled_count=len(c_unrec),
                unreconciled_amount=sum((t.amount for t in c_unrec), start=ZERO).quantize(ORE),
                missing_receipt_count=len(c_missing),
                missing_receipt_amount=sum((t.amount for t in c_missing), start=ZERO).quantize(ORE),
                matched_count=c_matched,
                booked_count=c_booked,
                liability_balance=liab_bal,
            )
        )

    liab_views = tuple(
        LiabilityAccountBalance(
            account_number=acct_no,
            description=desc,
            balance=bal,
        )
        for acct_no, (desc, bal) in sorted(balances.items())
    )
    total_liab = sum((item.balance for item in liab_views), start=ZERO).quantize(ORE)

    return FirmakortSummaryView(
        company_id=company.id,
        total_cards=len(cards),
        active_cards=sum(1 for c in cards if c.active),
        unreconciled_count=unrec_count,
        unreconciled_amount=unrec_amount.quantize(ORE),
        matched_count=matched_count,
        booked_count=booked_count,
        ignored_count=ignored_count,
        missing_receipt_count=missing_count,
        missing_receipt_amount=missing_amount.quantize(ORE),
        total_liability_balance=total_liab,
        liability_accounts=liab_views,
        cardholders=tuple(cardholders),
    )
