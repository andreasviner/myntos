"""Multi-bank-account GL mapping, balance comparisons, and split-voucher matching."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankMatchMismatchError,
    InvalidBankStatementError,
    UnsupportedStatementCurrencyError,
    VoucherAlreadyMatchedError,
)
from myntos.domain.bank.models import (
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import BankConnectedAccount, BankVoucherSplitLine
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.ledger import kontoplan, period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT, CASH_ACCOUNT, CREDIT_CARD_ACCOUNT
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    BankAccountNotFoundError,
    ClosedFinancialYearError,
    CompanyNotFoundError,
    InactiveAccountError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO

from ._common import (
    _MAX_PG_INT32,
    _ORE,
    MATCH_SPLIT_VOUCHER,
    MAX_MULTI_VOUCHER_MATCHES,
    bank_movement,
    get_line,
    is_line_matched_clause,
    reversed_vouchers,
)
from .sources import closing_balance_holds
from .suggestions import connected_accounts_by_bank_account

# --- Multi-bank-account GL mapping & balance comparison (#73) ---------------------

BalanceCheckStatus = Literal["avstemt", "avvik", "mangler_utskrift"]


@dataclass(frozen=True)
class BankAccountBalanceComparison:
    """Comparison between a company bank account's latest statement and its mapped GL account."""

    company_id: int
    bank_account_id: int
    account: str
    label: str | None
    currency: str
    ledger_account_number: str
    ledger_account_description: str | None
    as_of: date
    gl_balance: Decimal
    statement_closing_balance: Decimal | None
    statement_date: date | None
    statement_id: int | None
    difference: Decimal | None
    unmatched_line_count: int
    status: BalanceCheckStatus
    connected_account_id: int | None = None
    psd2_booked_balance: Decimal | None = None
    psd2_available_balance: Decimal | None = None
    psd2_balance_currency: str | None = None
    psd2_balance_fetched_at: datetime | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_consent_status: str | None = None
    live_gl_difference: Decimal | None = None
    shared_ledger_account: bool = False
    shared_bank_account_count: int = 1
    combined_bank_balance: Decimal | None = None
    combined_difference: Decimal | None = None


@dataclass(frozen=True)
class SplitVoucherResult:
    """One posted bank voucher reconciled across two or more bank statement lines."""

    voucher: Transaction
    direction: CashFlowDirection
    total_amount: Decimal
    lines: tuple[BankStatementLine, ...]
    splits: tuple[BankVoucherSplitLine, ...]


async def update_bank_account_gl_mapping(
    db: AsyncSession,
    *,
    company: Company,
    bank_account_pk: int,
    ledger_account_number: str | None,
    currency: str | None = None,
) -> CompanyBankAccount:
    """Map a company's physical bank account to a GL account (default 1920) and currency.

    Validates that the bank account belongs to ``company`` (404 otherwise),
    that any named GL account exists in the company's chart of accounts, is
    active, and is a balance-sheet asset or liability account (e.g. ``1920``,
    ``1921``, ``1925``, or ``2390`` driftskreditt). Non-default mapped accounts
    are also flagged ``is_bank_account = True`` so bank matching and cash-flow
    summaries count their movements consistently.
    """
    if bank_account_pk < 1 or bank_account_pk > _MAX_PG_INT32:
        raise BankAccountNotFoundError("finner ikke bankkontoen")
    locked_company = await db.scalar(
        select(Company.id)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")

    bank_account = await db.scalar(
        select(CompanyBankAccount)
        .where(
            CompanyBankAccount.id == bank_account_pk,
            CompanyBankAccount.company_id == company.id,
        )
        .execution_options(populate_existing=True)
    )
    if bank_account is None:
        raise BankAccountNotFoundError("finner ikke bankkontoen")

    cleaned_gl = ledger_account_number.strip() if ledger_account_number is not None else None
    if cleaned_gl == "":
        cleaned_gl = None

    if cleaned_gl is not None:
        if "\x00" in cleaned_gl:
            raise AccountNotFoundError(
                f"finner ikke hovedbokskonto {cleaned_gl.replace(chr(0), '')} i kontoplanen"
            )
        gl_account = await db.scalar(
            select(Account)
            .where(
                Account.company_id == company.id,
                Account.account_number == cleaned_gl,
            )
            .execution_options(populate_existing=True)
        )
        if gl_account is None:
            raise AccountNotFoundError(f"finner ikke hovedbokskonto {cleaned_gl} i kontoplanen")
        if not gl_account.is_active:
            raise InactiveAccountError(
                f"hovedbokskonto {cleaned_gl} er deaktivert. Aktiver den i kontoplanen først"
            )
        if gl_account.account_type not in {
            AccountType.EIENDEL,
            AccountType.GJELD,
        } or gl_account.account_number in {CASH_ACCOUNT, CREDIT_CARD_ACCOUNT}:
            raise InvalidBankStatementError(
                f"konto {cleaned_gl} ({gl_account.description}) er ikke en balansekonto for bank "
                "eller driftskreditt. Velg en eiendels- eller gjeldskonto (for eksempel 1920, "
                "1921, 1925 eller 2390)"
            )
        kontoplan.check_may_be_bank(gl_account)
        if gl_account.account_number not in {BANK_ACCOUNT, CASH_ACCOUNT, CREDIT_CARD_ACCOUNT}:
            gl_account.is_bank_account = True

    if currency is not None:
        norm_ccy = currency.strip().upper()
        if norm_ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
            raise UnsupportedStatementCurrencyError(
                f"valutaen {norm_ccy or '(tom)'} støttes ikke for bankkonto"
            )
        bank_account.currency = norm_ccy

    bank_account.ledger_account_number = cleaned_gl
    await db.flush()
    return bank_account


async def _gl_balance_as_of(
    db: AsyncSession,
    *,
    company_id: int,
    gl_number: str,
    cutoff: date,
) -> Decimal:
    """Cumulative posted debit minus credit on ``gl_number`` up to ``cutoff``."""
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company_id,
                Account.company_id == company_id,
                Account.account_number == gl_number,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= cutoff,
            )
        )
    ).one()
    return (Decimal(str(row[0])) - Decimal(str(row[1]))).quantize(_ORE)


async def compare_all_bank_account_balances(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date | None = None,
    include_psd2: bool = True,
) -> list[BankAccountBalanceComparison]:
    """Compare every registered bank account on ``company`` against its mapped GL account.

    When multiple physical bank accounts share the same general ledger account
    (for example a current account and a savings account both mapped to ``1920``),
    the ledger only holds their combined balance. Comparing each bank account
    individually against the whole ``1920`` balance would show a false
    discrepancy on every row even when the books agree. Shared accounts are
    therefore aggregated per ``ledger_account_number`` for ``combined_bank_balance``,
    ``combined_difference``, ``difference``, and ``status``, while preserving
    each account's own ``statement_closing_balance`` and PSD2 balances.
    """
    accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id)
        )
    )
    connected_map = (
        await connected_accounts_by_bank_account(db, company=company) if include_psd2 else {}
    )
    raw_results: list[BankAccountBalanceComparison] = []
    for bank_account in accounts:
        raw_results.append(
            await _compare_single_account(
                db,
                company=company,
                bank_account=bank_account,
                as_of=as_of,
                connected_account=connected_map.get(bank_account.id),
                include_psd2=include_psd2,
            )
        )

    # Group by mapped GL account so shared-ledger bank accounts compare their
    # combined bank balance against the shared GL balance.
    by_gl: dict[str, list[BankAccountBalanceComparison]] = {}
    for item in raw_results:
        by_gl.setdefault(item.ledger_account_number, []).append(item)

    gl_overrides: dict[int, BankAccountBalanceComparison] = {}
    for gl_number, group in by_gl.items():
        if len(group) == 1:
            single = group[0]
            gl_overrides[single.bank_account_id] = replace(
                single,
                shared_ledger_account=False,
                shared_bank_account_count=1,
                combined_bank_balance=single.statement_closing_balance,
                combined_difference=single.difference,
            )
            continue

        count = len(group)
        with_stmt = [item for item in group if item.statement_closing_balance is not None]
        nok_psd2 = [
            item
            for item in group
            if item.psd2_booked_balance is not None
            and (item.psd2_balance_currency or item.currency).upper() == camt.NOK
        ]

        if with_stmt:
            group_cutoff = as_of or max(item.as_of for item in with_stmt)
            matching_row = next((item for item in group if item.as_of == group_cutoff), None)
            group_gl_balance = (
                matching_row.gl_balance
                if matching_row is not None
                else await _gl_balance_as_of(
                    db, company_id=company.id, gl_number=gl_number, cutoff=group_cutoff
                )
            )
            combined_bank = sum(
                (
                    item.statement_closing_balance
                    for item in with_stmt
                    if item.statement_closing_balance is not None
                ),
                ZERO,
            ).quantize(_ORE)
            combined_diff = (group_gl_balance - combined_bank).quantize(_ORE)
            combined_live_diff: Decimal | None = None
            if nok_psd2:
                combined_psd2 = sum(
                    (
                        item.psd2_booked_balance
                        for item in nok_psd2
                        if item.psd2_booked_balance is not None
                    ),
                    ZERO,
                ).quantize(_ORE)
                combined_live_diff = (group_gl_balance - combined_psd2).quantize(_ORE)

            for item in group:
                has_nok_psd2 = (
                    item.psd2_booked_balance is not None
                    and (item.psd2_balance_currency or item.currency).upper() == camt.NOK
                )
                row_live_diff = combined_live_diff if has_nok_psd2 else item.live_gl_difference
                if item.statement_closing_balance is not None:
                    row_status: BalanceCheckStatus = "avstemt" if combined_diff == ZERO else "avvik"
                    gl_overrides[item.bank_account_id] = replace(
                        item,
                        as_of=group_cutoff,
                        gl_balance=group_gl_balance,
                        difference=combined_diff,
                        status=row_status,
                        live_gl_difference=row_live_diff,
                        shared_ledger_account=True,
                        shared_bank_account_count=count,
                        combined_bank_balance=combined_bank,
                        combined_difference=combined_diff,
                    )
                else:
                    gl_overrides[item.bank_account_id] = replace(
                        item,
                        as_of=group_cutoff,
                        gl_balance=group_gl_balance,
                        difference=None,
                        status="mangler_utskrift",
                        live_gl_difference=row_live_diff,
                        shared_ledger_account=True,
                        shared_bank_account_count=count,
                        combined_bank_balance=combined_bank,
                        combined_difference=combined_diff,
                    )
        else:
            combined_live_diff = None
            if nok_psd2:
                group_cutoff = as_of or max(item.as_of for item in nok_psd2)
                matching_row = next((item for item in group if item.as_of == group_cutoff), None)
                group_gl_balance = (
                    matching_row.gl_balance
                    if matching_row is not None
                    else await _gl_balance_as_of(
                        db, company_id=company.id, gl_number=gl_number, cutoff=group_cutoff
                    )
                )
                combined_psd2 = sum(
                    (
                        item.psd2_booked_balance
                        for item in nok_psd2
                        if item.psd2_booked_balance is not None
                    ),
                    ZERO,
                ).quantize(_ORE)
                combined_live_diff = (group_gl_balance - combined_psd2).quantize(_ORE)
            for item in group:
                has_nok_psd2 = (
                    item.psd2_booked_balance is not None
                    and (item.psd2_balance_currency or item.currency).upper() == camt.NOK
                )
                gl_overrides[item.bank_account_id] = replace(
                    item,
                    live_gl_difference=(
                        combined_live_diff if has_nok_psd2 else item.live_gl_difference
                    ),
                    shared_ledger_account=True,
                    shared_bank_account_count=count,
                    combined_bank_balance=None,
                    combined_difference=None,
                )

    return [gl_overrides[item.bank_account_id] for item in raw_results]


async def _newest_statement_with_balance(
    db: AsyncSession,
    *,
    company_id: int,
    bank_account_id: int,
    until: date | None,
    include_psd2: bool,
) -> BankStatement | None:
    """The newest statement whose closing balance can be compared with the ledger."""
    query = (
        select(
            BankStatement,
            BankStatementFile.camt_version,
        )
        .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
        .where(
            BankStatement.company_id == company_id,
            BankStatement.bank_account_id == bank_account_id,
            BankStatement.has_verified_balance.is_(True),
        )
        .order_by(BankStatement.to_date.desc(), BankStatement.id.desc())
    )
    if not include_psd2:
        from myntos.integrations import open_banking

        query = query.where(
            BankStatementFile.camt_version.notin_(open_banking.psd2_statement_formats())
        )
    if until is not None:
        query = query.where(BankStatement.to_date <= until)
    for statement, statement_format in (await db.execute(query)).tuples():
        if closing_balance_holds(
            statement_format=statement_format,
            verified=True,
            imported_at=statement.imported_at,
            to_date=statement.to_date,
        ):
            return statement
    return None


async def _compare_single_account(
    db: AsyncSession,
    *,
    company: Company,
    bank_account: CompanyBankAccount,
    as_of: date | None,
    connected_account: BankConnectedAccount | None = None,
    include_psd2: bool = True,
) -> BankAccountBalanceComparison:
    latest_stmt = await _newest_statement_with_balance(
        db,
        company_id=company.id,
        bank_account_id=bank_account.id,
        until=as_of,
        include_psd2=include_psd2,
    )

    cutoff = as_of or (
        latest_stmt.to_date if latest_stmt is not None else faktura_payments.today_in_norway()
    )
    gl_number = bank_account.effective_ledger_account
    gl_account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == gl_number,
        )
    )

    gl_balance = await _gl_balance_as_of(
        db, company_id=company.id, gl_number=gl_number, cutoff=cutoff
    )

    unmatched_query = select(func.count(BankStatementLine.id)).where(
        BankStatementLine.company_id == company.id,
        BankStatementLine.bank_account_id == bank_account.id,
        BankStatementLine.booking_date <= cutoff,
        ~is_line_matched_clause(),
    )
    if not include_psd2:
        from myntos.integrations import open_banking

        unmatched_query = (
            unmatched_query.join(BankStatement, BankStatement.id == BankStatementLine.statement_id)
            .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
            .where(BankStatementFile.camt_version.notin_(open_banking.psd2_statement_formats()))
        )
    unmatched_count_raw = await db.scalar(unmatched_query)
    unmatched_count = int(unmatched_count_raw or 0)

    if latest_stmt is None:
        stmt_balance: Decimal | None = None
        stmt_date: date | None = None
        stmt_id: int | None = None
        difference: Decimal | None = None
        check_status: BalanceCheckStatus = "mangler_utskrift"
    else:
        stmt_balance = latest_stmt.closing_balance.quantize(_ORE)
        stmt_date = latest_stmt.to_date
        stmt_id = latest_stmt.id
        difference = (gl_balance - stmt_balance).quantize(_ORE)
        check_status = "avstemt" if difference == ZERO else "avvik"

    currency = bank_account.currency or camt.NOK
    connected_account_id: int | None = None
    psd2_booked_balance: Decimal | None = None
    psd2_available_balance: Decimal | None = None
    psd2_balance_currency: str | None = None
    psd2_balance_fetched_at: datetime | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_consent_status: str | None = None
    live_gl_difference: Decimal | None = None

    if connected_account is not None:
        connected_account_id = connected_account.id
        if connected_account.booked_balance is not None:
            psd2_booked_balance = connected_account.booked_balance.quantize(_ORE)
        if connected_account.available_balance is not None:
            psd2_available_balance = connected_account.available_balance.quantize(_ORE)
        psd2_balance_currency = (
            connected_account.balance_currency or connected_account.currency or currency
        ).upper()
        psd2_balance_fetched_at = connected_account.balance_fetched_at
        psd2_last_synced_at = connected_account.last_synced_at
        psd2_consent_status = (
            connected_account.consent.status if connected_account.consent is not None else None
        )
        effective_psd2_ccy = (psd2_balance_currency or currency).upper()
        if psd2_booked_balance is not None and effective_psd2_ccy == camt.NOK:
            live_gl_difference = (gl_balance - psd2_booked_balance).quantize(_ORE)

    return BankAccountBalanceComparison(
        company_id=company.id,
        bank_account_id=bank_account.id,
        account=bank_account.account,
        label=bank_account.label,
        currency=currency,
        ledger_account_number=gl_number,
        ledger_account_description=gl_account.description if gl_account is not None else None,
        as_of=cutoff,
        gl_balance=gl_balance,
        statement_closing_balance=stmt_balance,
        statement_date=stmt_date,
        statement_id=stmt_id,
        difference=difference,
        unmatched_line_count=unmatched_count,
        status=check_status,
        connected_account_id=connected_account_id,
        psd2_booked_balance=psd2_booked_balance,
        psd2_available_balance=psd2_available_balance,
        psd2_balance_currency=psd2_balance_currency,
        psd2_balance_fetched_at=psd2_balance_fetched_at,
        psd2_last_synced_at=psd2_last_synced_at,
        psd2_consent_status=psd2_consent_status,
        live_gl_difference=live_gl_difference,
    )


async def split_voucher_across_lines(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pk: int,
    line_pks: Sequence[int],
    user_id: int | None,
) -> SplitVoucherResult:
    """Reconcile ONE posted bank voucher across two or more bank statement lines.

    Validates company ownership on the voucher and every bank line first (so any
    sibling-company id answers 404), enforces period locks and open financial
    years on every line's ``booking_date``, checks that neither the voucher nor
    any line is already reconciled, and verifies that every line matches the
    voucher's direction and sums to the voucher's bank movement to the exact øre.
    """
    if len(line_pks) > MAX_MULTI_VOUCHER_MATCHES:
        raise BankMatchMismatchError(
            f"ett bilag kan fordeles på høyst {MAX_MULTI_VOUCHER_MATCHES} banklinjer samtidig"
        )

    # Enforce canonical BankStatementLine (ASC) -> Transaction lock order (matching
    # confirm_match and match_multiple_vouchers) so foreign IDs still 404 and
    # concurrent split/match requests cannot AB-BA deadlock on PG FK triggers.
    unique_line_pks = list(dict.fromkeys(line_pks))
    locked_by_pk: dict[int, BankStatementLine] = {}
    for line_pk in sorted(unique_line_pks):
        locked_by_pk[line_pk] = await get_line(
            db, company=company, line_pk=line_pk, for_update=True
        )
    lines: list[BankStatementLine] = [locked_by_pk[pk] for pk in unique_line_pks]
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
    await db.scalar(select(Transaction.id).where(Transaction.id == voucher.id).with_for_update())

    if len(unique_line_pks) != len(line_pks):
        raise BankMatchMismatchError("samme banklinje kan ikke velges to ganger for ett bilag")
    if len(lines) < 2:
        raise BankMatchMismatchError(
            "velg minst to banklinjer for å fordele ett bilag på flere banklinjer"
        )

    if voucher.posted_at is None:
        raise BankMatchMismatchError(
            f"bilag {voucher.transaction_id} er ikke bokført og kan ikke avstemmes mot banken"
        )
    rev_ids = await reversed_vouchers(db, [voucher.id])
    if voucher.reverses_transaction_pk is not None or voucher.id in rev_ids:
        raise BankMatchMismatchError(
            f"bilag {voucher.transaction_id} er reversert, eller er selv en reversering, "
            "og forklarer ikke lenger noen bevegelse på kontoen"
        )

    movement = bank_movement(voucher)
    if movement is None:
        raise BankMatchMismatchError(
            f"bilag {voucher.transaction_id} har ingen bevegelse på bankkonto (1920 eller "
            "bankmerket konto), så det kan ikke fordeles på banklinjer"
        )
    voucher_dir = CashFlowDirection.INN if movement > ZERO else CashFlowDirection.UT

    # Check voucher is not already matched anywhere (1:1, 1:N, or N:1).
    already_single = await db.scalar(
        select(BankStatementLine.id).where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.transaction_pk == voucher.id,
        )
    )
    already_multi = await db.scalar(
        select(BankLineVoucherMatch.id).where(
            BankLineVoucherMatch.company_id == company.id,
            BankLineVoucherMatch.transaction_pk == voucher.id,
        )
    )
    already_split = await db.scalar(
        select(BankVoucherSplitLine.id).where(
            BankVoucherSplitLine.company_id == company.id,
            BankVoucherSplitLine.transaction_pk == voucher.id,
        )
    )
    already_transfer = await db.scalar(
        select(BankLineTransferPair.id).where(
            BankLineTransferPair.company_id == company.id,
            BankLineTransferPair.transaction_pk == voucher.id,
        )
    )
    if (
        already_single is not None
        or already_multi is not None
        or already_split is not None
        or already_transfer is not None
    ):
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot banken"
        )

    # Check every selected bank line is unmatched and in an open period/year.
    already_split_lines = set(
        await db.scalars(
            select(BankVoucherSplitLine.bank_line_id).where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.bank_line_id.in_(unique_line_pks),
            )
        )
    )
    for line in lines:
        if line.is_matched or line.id in already_split_lines:
            raise BankLineAlreadyMatchedError(f"banklinje {line.id} er allerede avstemt")
        await period_locks.require_period_open(db, company=company, on=line.booking_date)
        fy = await db.scalar(
            select(FinancialYear)
            .where(
                FinancialYear.company_id == company.id,
                FinancialYear.year == line.booking_date.year,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if fy is not None and fy.closed_at is not None:
            raise ClosedFinancialYearError(
                f"regnskapsåret {line.booking_date.year} er avsluttet. "
                "Gjenåpne året under Årsavslutning før banklinjene kan avstemmes"
            )
        if line.direction is not voucher_dir:
            raise BankMatchMismatchError(
                f"banklinje {line.id} går {line.direction.value}, men bilag "
                f"{voucher.transaction_id} gjelder {voucher_dir.value}. Alle linjer må ha samme "
                "retning som bilaget"
            )

    lines_sum = sum((line.amount for line in lines), ZERO).quantize(_ORE)
    expected_abs = abs(movement).quantize(_ORE)
    if lines_sum != expected_abs:
        raise BankMatchMismatchError(
            f"summen av de valgte banklinjene ({voucher_dir.value} {_kroner(lines_sum)} kr) "
            f"stemmer ikke med bilag {voucher.transaction_id} ({voucher_dir.value} "
            f"{_kroner(expected_abs)} kr). Beløpet må gå opp på øret"
        )

    now = utc_now()
    created_splits: list[BankVoucherSplitLine] = []
    for line in lines:
        split_row = BankVoucherSplitLine(
            company_id=company.id,
            transaction_pk=voucher.id,
            bank_line_id=line.id,
            allocated_amount=line.amount.quantize(_ORE),
            matched_at=now,
            matched_by_user_id=user_id,
        )
        db.add(split_row)
        created_splits.append(split_row)
        line.match_kind = MATCH_SPLIT_VOUCHER
        line.matched_at = now
        line.matched_by_user_id = user_id

    try:
        await db.flush()
    except IntegrityError as error:
        raise BankLineAlreadyMatchedError(
            "en av banklinjene ble avstemt samtidig. Prøv igjen"
        ) from error

    return SplitVoucherResult(
        voucher=voucher,
        direction=voucher_dir,
        total_amount=expected_abs,
        lines=tuple(lines),
        splits=tuple(created_splits),
    )


async def connected_bank_names_by_company(
    db: AsyncSession,
    company_ids: Sequence[int],
) -> dict[int, tuple[dict[int, str], dict[str, str]]]:
    """Return synced PSD2 bank-account names per company in one batched query.

    Maps each company id to ``(by_bank_account_id, by_digits)`` so company
    serializers can attach bank-provided names (e.g. ``Firmak``, ``Sponset``)
    strictly within the same company without N+1 queries.
    """
    ids = list(dict.fromkeys(company_ids))
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(
                BankConnectedAccount.company_id,
                BankConnectedAccount.company_bank_account_id,
                BankConnectedAccount.bban,
                BankConnectedAccount.iban,
                BankConnectedAccount.name,
            )
            .where(
                BankConnectedAccount.company_id.in_(ids),
                BankConnectedAccount.name.is_not(None),
            )
            .order_by(BankConnectedAccount.updated_at.desc(), BankConnectedAccount.id.desc())
        )
    ).all()
    result: dict[int, tuple[dict[int, str], dict[str, str]]] = {}
    for company_id, ba_id, bban, iban, raw_name in rows:
        name = (raw_name or "").strip()
        if not name:
            continue
        by_id, by_digits = result.setdefault(company_id, ({}, {}))
        if ba_id is not None and ba_id not in by_id:
            by_id[ba_id] = name
        for raw_ref in (bban, iban):
            if not raw_ref:
                continue
            digits = "".join(ch for ch in raw_ref if ch.isdigit())
            key = digits[-11:] if len(digits) >= 11 else digits
            if key and key not in by_digits:
                by_digits[key] = name
    return result


def resolve_connected_bank_name(
    bank_account_id: int,
    account_ref: str,
    lookup: tuple[dict[int, str], dict[str, str]] | None,
) -> str | None:
    """Resolve a synced PSD2 bank-account name for one ``CompanyBankAccount``."""
    if lookup is None:
        return None
    by_id, by_digits = lookup
    if bank_account_id in by_id:
        return by_id[bank_account_id]
    digits = "".join(ch for ch in account_ref if ch.isdigit())
    key = digits[-11:] if len(digits) >= 11 else digits
    return by_digits.get(key) if key else None
