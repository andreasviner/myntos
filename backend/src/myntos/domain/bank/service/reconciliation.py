"""Confirming, multi-matching, and removing voucher-to-bank-line matches."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.core.clock import utc_now
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankLineNotFoundError,
    BankMatchMismatchError,
    BankStatementConflictError,
    VoucherAlreadyMatchedError,
)
from myntos.domain.bank.models import (
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import BankVoucherSplitLine
from myntos.domain.ledger import period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT
from myntos.domain.ledger.errors import ClosedFinancialYearError
from myntos.domain.ledger.models import (
    Account,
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
    MATCH_CONFIRMED,
    MATCH_INTERNAL_TRANSFER,
    MATCH_MULTI_VOUCHER,
    MATCH_SPLIT_VOUCHER,
    MAX_MULTI_VOUCHER_MATCHES,
    UnmatchedBankVoucher,
    bank_movement,
    get_line,
    reversed_vouchers,
)

# --- Reconciling -------------------------------------------------------------------


async def _assert_line_period_open(
    db: AsyncSession,
    *,
    company: Company,
    on: date,
    action: str,
) -> None:
    """Refuse bank reconciliation changes inside a locked month or closed financial year."""
    await period_locks.require_period_open(db, company=company, on=on)
    financial_year = await db.scalar(
        select(FinancialYear)
        .where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if financial_year is not None and financial_year.closed_at is not None:
        raise ClosedFinancialYearError(
            f"regnskapsåret {on.year} er avsluttet. Gjenåpne året under Årsavslutning før {action}"
        )


def _net_on_accounts(voucher: Transaction, account_numbers: set[str]) -> Decimal | None:
    """Signed net movement of ``voucher`` across ``account_numbers``, or ``None`` if none/zero."""
    has_line = False
    net = ZERO
    for tx_line in voucher.lines:
        if tx_line.account.account_number in account_numbers:
            has_line = True
            net += tx_line.debit - tx_line.credit
    if not has_line or net == ZERO:
        return None
    return net.quantize(_ORE)


async def _assert_explains(db: AsyncSession, line: BankStatementLine, voucher: Transaction) -> None:
    """Refuse a voucher that cannot be the booking of ``line``.

    Checks posted status, non-reversed standing, bank-account movement on
    ``1920`` / the statement's mapped ledger account / any ``is_bank_account``
    account (matching :func:`list_unmatched_bank_vouchers` so manual and
    SAF-T-imported bank vouchers can also be confirmed 1:1), and exact amount
    and direction equality. No date window is enforced here so users can match
    a bank line to an existing voucher even when booking dates differ.
    """
    if voucher.posted_at is None:
        raise BankMatchMismatchError("bilaget er ikke bokført og kan ikke avstemmes mot banken")
    if voucher.reverses_transaction_pk is not None or await reversed_vouchers(db, [voucher.id]):
        raise BankMatchMismatchError(
            "bilaget er reversert, eller er selv en reversering, og forklarer ikke lenger "
            "noen bevegelse på kontoen"
        )
    dedicated_account: str | None = None
    if line.bank_account_id is not None:
        bank_acct = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == line.bank_account_id,
                CompanyBankAccount.company_id == line.company_id,
            )
        )
        if bank_acct is not None and bank_acct.effective_ledger_account != BANK_ACCOUNT:
            dedicated_account = bank_acct.effective_ledger_account
    movement: Decimal | None = None
    if dedicated_account is not None:
        movement = _net_on_accounts(voucher, {dedicated_account})
    if movement is None:
        movement = _net_on_accounts(voucher, {BANK_ACCOUNT})
    if movement is None:
        movement = bank_movement(voucher)
    if movement is None:
        raise BankMatchMismatchError(
            "bilaget er ikke ført mot bankkontoen (1920), så det kan ikke være banklinjens føring"
        )
    voucher_dir = CashFlowDirection.INN if movement > ZERO else CashFlowDirection.UT
    voucher_amount = abs(movement).quantize(_ORE)
    if voucher_dir is not line.direction or voucher_amount != line.amount:
        raise BankMatchMismatchError(
            f"bilaget gjelder {voucher_dir.value} {voucher_amount} kroner, mens "
            f"banklinjen er {line.direction.value} {line.amount} kroner. Beløpet må være "
            "det samme"
        )


async def _link(
    db: AsyncSession,
    line: BankStatementLine,
    voucher: Transaction,
    *,
    kind: str,
    user_id: int | None,
) -> BankStatementLine:
    owner = await db.scalar(
        select(BankStatementLine.id).where(
            BankStatementLine.company_id == line.company_id,
            BankStatementLine.transaction_pk == voucher.id,
        )
    )
    if owner is not None and owner != line.id:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
        )
    multi_owner = await db.scalar(
        select(BankLineVoucherMatch.bank_line_id).where(
            BankLineVoucherMatch.company_id == line.company_id,
            BankLineVoucherMatch.transaction_pk == voucher.id,
        )
    )
    if multi_owner is not None:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
        )
    split_owner = await db.scalar(
        select(BankVoucherSplitLine.bank_line_id).where(
            BankVoucherSplitLine.company_id == line.company_id,
            BankVoucherSplitLine.transaction_pk == voucher.id,
        )
    )
    if split_owner is not None:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot flere banklinjer"
        )
    transfer_owner = await db.scalar(
        select(BankLineTransferPair.id).where(
            BankLineTransferPair.company_id == line.company_id,
            BankLineTransferPair.transaction_pk == voucher.id,
        )
    )
    if transfer_owner is not None:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot en intern overføring"
        )
    line.transaction_pk = voucher.id
    line.transaction = voucher
    line.match_kind = kind
    line.matched_at = utc_now()
    line.matched_by_user_id = user_id
    try:
        await db.flush()
    except IntegrityError as error:
        # Two people confirming the same voucher against two lines at once.
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
        ) from error
    return line


async def confirm_match(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    voucher_pk: int,
    user_id: int | None,
) -> BankStatementLine:
    """Record that ``voucher_pk`` is the booking of the bank line.

    A link and nothing else: the voucher is read, never written. The voucher is
    looked up through the company like every other sub-resource, so a voucher id
    from the company next door is not found rather than linked.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    # Resolve the voucher inside ``company`` before judging line state or period
    # locks so a sibling company's voucher id always answers 404.
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    await _assert_line_period_open(
        db,
        company=company,
        on=line.booking_date,
        action="banklinjen kan avstemmes",
    )
    from .booking import (
        _lock_matching_psd2_instructions,
        _mark_matching_psd2_instruction_settled,
    )

    locked_psd2 = await _lock_matching_psd2_instructions(db, company=company, line=line)
    # Lock Transaction FOR UPDATE after BankStatementLine and BankPaymentInstruction
    # (canonical order) so concurrent confirm_match / match_multiple_vouchers /
    # split_voucher_across_lines / book_psd2_payment stay serialized & deadlock-free.
    await db.execute(select(Transaction.id).where(Transaction.id == voucher.id).with_for_update())
    await _assert_explains(db, line, voucher)
    linked = await _link(db, line, voucher, kind=MATCH_CONFIRMED, user_id=user_id)
    await _mark_matching_psd2_instruction_settled(
        db,
        company=company,
        line=linked,
        transaction=voucher,
        locked_instructions=locked_psd2,
    )
    return linked


async def list_unmatched_bank_vouchers(
    db: AsyncSession,
    *,
    company: Company,
    direction: CashFlowDirection | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    limit: int = 200,
) -> list[UnmatchedBankVoucher]:
    """Standing posted bank vouchers in ``company`` not yet linked to any bank line.

    Counts vouchers with a non-zero net movement on ``1920`` or any account
    marked ``is_bank_account`` in the chart of accounts. Excludes reversals,
    reversed vouchers, and vouchers already matched via either 1:1 or
    multi-voucher reconciliation.
    """
    reversal = aliased(Transaction, name="cancelling_voucher")
    claimed = (
        select(BankStatementLine.transaction_pk)
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )
    claimed_multi = (
        select(BankLineVoucherMatch.transaction_pk)
        .where(BankLineVoucherMatch.company_id == company.id)
        .scalar_subquery()
    )
    claimed_split = (
        select(BankVoucherSplitLine.transaction_pk)
        .where(BankVoucherSplitLine.company_id == company.id)
        .scalar_subquery()
    )
    claimed_transfer = (
        select(BankLineTransferPair.transaction_pk)
        .where(
            BankLineTransferPair.company_id == company.id,
            BankLineTransferPair.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )
    bank_line_exists = (
        select(TransactionLine.id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            TransactionLine.transaction_pk == Transaction.id,
            Account.company_id == company.id,
            or_(Account.account_number == BANK_ACCOUNT, Account.is_bank_account.is_(True)),
        )
        .exists()
    )
    query = (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id).where(reversal.reverses_transaction_pk == Transaction.id).exists(),
            bank_line_exists,
            Transaction.id.not_in(claimed),
            Transaction.id.not_in(claimed_multi),
            Transaction.id.not_in(claimed_split),
            Transaction.id.not_in(claimed_transfer),
        )
        .options(
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
        )
        .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
    )
    if from_date is not None:
        query = query.where(Transaction.transaction_date >= from_date)
    if to_date is not None:
        query = query.where(Transaction.transaction_date <= to_date)

    rows = await db.scalars(query)
    needle = search.strip().lower() if search and search.strip() else None
    needle_compact = needle.replace(" ", "") if needle is not None else None
    found: list[UnmatchedBankVoucher] = []
    for voucher in rows:
        movement = bank_movement(voucher)
        if movement is None:
            continue
        voucher_dir = CashFlowDirection.INN if movement > ZERO else CashFlowDirection.UT
        if direction is not None and voucher_dir is not direction:
            continue
        bank_acc = next(
            (
                tx_line.account.account_number
                for tx_line in voucher.lines
                if tx_line.account.account_number == BANK_ACCOUNT or tx_line.account.is_bank_account
            ),
            BANK_ACCOUNT,
        )
        party_name = next(
            (tx_line.party.name for tx_line in voucher.lines if tx_line.party is not None),
            None,
        )
        amount = abs(movement).quantize(_ORE)
        if needle is not None and needle_compact is not None:
            amount_dot = f"{amount:.2f}"
            amount_comma = amount_dot.replace(".", ",")
            haystack = " ".join(
                part
                for part in (
                    voucher.transaction_id,
                    voucher.description,
                    party_name or "",
                    voucher.transaction_date.isoformat(),
                    voucher.transaction_date.strftime("%d.%m.%Y"),
                    bank_acc,
                    amount_dot,
                    amount_comma,
                )
                if part
            ).lower()
            if needle not in haystack and needle_compact not in haystack.replace(" ", ""):
                continue
        found.append(
            UnmatchedBankVoucher(
                voucher_id=voucher.id,
                voucher_no=voucher.transaction_id,
                occurred_on=voucher.transaction_date,
                description=voucher.description,
                amount=amount,
                direction=voucher_dir,
                bank_account=bank_acc,
                party_name=party_name,
            )
        )
        if len(found) >= limit:
            break
    return found


async def match_multiple_vouchers(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    voucher_pks: Sequence[int],
    user_id: int | None,
) -> BankStatementLine:
    """Reconcile one bank statement line against two or more existing posted vouchers.

    Every voucher is looked up inside ``company`` before judging line state or
    period locks so a sibling company's voucher id always answers 404.
    Validates period locks and open financial year on ``line.booking_date``,
    that every voucher is posted, standing (neither a reversal nor reversed),
    not already matched to any bank line, moves money in ``line.direction`` on
    ``1920`` or a bank-marked account, and that the exact ``Decimal`` sum of
    the selected vouchers' bank movements equals ``line.amount``.
    """
    if len(voucher_pks) > MAX_MULTI_VOUCHER_MATCHES:
        raise BankMatchMismatchError(
            f"en banklinje kan kobles mot høyst {MAX_MULTI_VOUCHER_MATCHES} bilag samtidig"
        )
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)

    # Resolve every unique voucher inside ``company`` first so foreign ids
    # always answer 404 regardless of line state or duplicate/count errors.
    unique_pks = list(dict.fromkeys(voucher_pks))
    vouchers: list[Transaction] = []
    for voucher_pk in unique_pks:
        vouchers.append(
            await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
        )

    if len(unique_pks) != len(voucher_pks):
        raise BankMatchMismatchError(
            "samme bilag kan ikke velges to ganger for den samme banklinjen"
        )
    if len(vouchers) < 2:
        raise BankMatchMismatchError("velg minst to bilag for å koble en banklinje til flere bilag")
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")

    await _assert_line_period_open(
        db,
        company=company,
        on=line.booking_date,
        action="banklinjen kan avstemmes",
    )

    # Lock target vouchers in ascending Transaction.id order (after BankStatementLine)
    # before checking cross-table uniqueness so concurrent confirm_match /
    # match_multiple_vouchers / split_voucher_across_lines stay serialized & deadlock-free.
    await db.execute(
        select(Transaction.id)
        .where(Transaction.id.in_(sorted(unique_pks)))
        .order_by(Transaction.id.asc())
        .with_for_update()
    )

    rev_ids = await reversed_vouchers(db, unique_pks)
    for voucher in vouchers:
        if voucher.posted_at is None:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} er ikke bokført og kan ikke avstemmes mot banken"
            )
        if voucher.reverses_transaction_pk is not None or voucher.id in rev_ids:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} er reversert, eller er selv en reversering, "
                "og forklarer ikke lenger noen bevegelse på kontoen"
            )

    already_single = set(
        await db.scalars(
            select(BankStatementLine.transaction_pk).where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.transaction_pk.in_(unique_pks),
            )
        )
    )
    already_multi = set(
        await db.scalars(
            select(BankLineVoucherMatch.transaction_pk).where(
                BankLineVoucherMatch.company_id == company.id,
                BankLineVoucherMatch.transaction_pk.in_(unique_pks),
            )
        )
    )
    already_split = set(
        await db.scalars(
            select(BankVoucherSplitLine.transaction_pk).where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.transaction_pk.in_(unique_pks),
            )
        )
    )
    already_transfer = set(
        await db.scalars(
            select(BankLineTransferPair.transaction_pk).where(
                BankLineTransferPair.company_id == company.id,
                BankLineTransferPair.transaction_pk.in_(unique_pks),
            )
        )
    )
    already_matched = already_single | already_multi | already_split | already_transfer
    for voucher in vouchers:
        if voucher.id in already_matched:
            raise VoucherAlreadyMatchedError(
                f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
            )

    dedicated_account: str | None = None
    if line.bank_account_id is not None:
        bank_acct = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == line.bank_account_id,
                CompanyBankAccount.company_id == line.company_id,
            )
        )
        if bank_acct is not None and bank_acct.effective_ledger_account != BANK_ACCOUNT:
            dedicated_account = bank_acct.effective_ledger_account

    expected_signed = (
        line.amount if line.direction is CashFlowDirection.INN else -line.amount
    ).quantize(_ORE)
    total_signed = ZERO
    for voucher in vouchers:
        movement = (
            _net_on_accounts(voucher, {dedicated_account})
            if dedicated_account is not None
            else None
        )
        if movement is None:
            movement = bank_movement(voucher)
        if movement is None:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} har ingen bevegelse på bankkonto (1920 eller "
                "bankmerket konto), så det kan ikke kobles mot banklinjen"
            )
        voucher_dir = CashFlowDirection.INN if movement > ZERO else CashFlowDirection.UT
        if voucher_dir is not line.direction:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} gjelder {voucher_dir.value} "
                f"{_kroner(abs(movement))} kr, mens banklinjen er {line.direction.value} "
                f"{_kroner(line.amount)} kr. Alle bilag må ha samme retning som banklinjen"
            )
        total_signed += movement

    total_signed = total_signed.quantize(_ORE)
    if total_signed != expected_signed:
        chosen_kr = _kroner(abs(total_signed))
        raise BankMatchMismatchError(
            f"summen av de valgte bilagene ({line.direction.value} {chosen_kr} kr) "
            f"stemmer ikke med banklinjen ({line.direction.value} {_kroner(line.amount)} kr). "
            "Beløpet må gå opp på øret"
        )

    now = utc_now()
    for voucher in vouchers:
        link = BankLineVoucherMatch(
            company_id=company.id,
            bank_line_id=line.id,
            transaction_pk=voucher.id,
            matched_at=now,
            matched_by_user_id=user_id,
        )
        link.transaction = voucher
        line.voucher_matches.append(link)
    line.match_kind = MATCH_MULTI_VOUCHER
    line.matched_at = now
    line.matched_by_user_id = user_id
    try:
        await db.flush()
    except IntegrityError as error:
        raise VoucherAlreadyMatchedError(
            "ett av bilagene ble avstemt mot en annen banklinje samtidig"
        ) from error
    return line


async def remove_match(db: AsyncSession, *, company: Company, line_pk: int) -> BankStatementLine:
    """Undo a reconciliation. The voucher(s) stay exactly as they were.

    Allowed in open periods because the link is our claim and not the ledger's:
    a match confirmed against the wrong one of two identical payments is a
    mistake in the reconciliation, and it is corrected by moving the link.
    Refused inside a locked month or closed financial year (409
    ``period_locked`` / ``closed_financial_year``), including any paired
    transfer or split-voucher sibling lines, so closed-period reconciliations
    cannot be altered silently. A voucher that was *posted* from the line stays
    posted; if that is what was wrong, the register's reversal is the way to
    undo it.
    """
    # Resolve sibling/paired line IDs unlocked first, then lock every involved
    # BankStatementLine in ascending id order so concurrent remove_match calls on
    # opposite legs of a split voucher or internal transfer cannot deadlock AB-BA.
    if line_pk < 1 or line_pk > _MAX_PG_INT32:
        raise BankLineNotFoundError("finner ikke banklinjen")
    target_row = (
        await db.execute(
            select(BankStatementLine.id, BankStatementLine.match_kind).where(
                BankStatementLine.id == line_pk,
                BankStatementLine.company_id == company.id,
            )
        )
    ).first()
    if target_row is None:
        raise BankLineNotFoundError("finner ikke banklinjen")

    ids_to_lock: set[int] = {int(target_row.id)}
    if target_row.match_kind == MATCH_SPLIT_VOUCHER:
        split_tx_pk = await db.scalar(
            select(BankVoucherSplitLine.transaction_pk).where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.bank_line_id == line_pk,
            )
        )
        if split_tx_pk is not None:
            ids_to_lock.update(
                int(sid)
                for sid in await db.scalars(
                    select(BankVoucherSplitLine.bank_line_id).where(
                        BankVoucherSplitLine.company_id == company.id,
                        BankVoucherSplitLine.transaction_pk == split_tx_pk,
                    )
                )
            )
    elif target_row.match_kind == MATCH_INTERNAL_TRANSFER:
        pair_ids = (
            await db.execute(
                select(BankLineTransferPair.from_line_id, BankLineTransferPair.to_line_id).where(
                    BankLineTransferPair.company_id == company.id,
                    or_(
                        BankLineTransferPair.from_line_id == line_pk,
                        BankLineTransferPair.to_line_id == line_pk,
                    ),
                )
            )
        ).first()
        if pair_ids is not None:
            ids_to_lock.update((int(pair_ids.from_line_id), int(pair_ids.to_line_id)))

    # Lock every involved BankStatementLine in strict ascending ID order. If a
    # concurrent split/transfer was committed after our unlocked pre-read and
    # reveals a sibling with a lower ID than what we already locked, roll back
    # the savepoint and re-lock the expanded set in ascending ID order so two
    # concurrent remove_match calls never AB-BA deadlock.
    locked_by_id: dict[int, BankStatementLine] = {}
    line: BankStatementLine | None = None
    split_row: BankVoucherSplitLine | None = None
    sibling_line_ids: list[int] = []
    pair_row: BankLineTransferPair | None = None
    paired_ids: list[int] = []

    for _ in range(4):
        async with db.begin_nested() as sp:
            locked_lines = list(
                await db.scalars(
                    select(BankStatementLine)
                    .where(
                        BankStatementLine.company_id == company.id,
                        BankStatementLine.id.in_(sorted(ids_to_lock)),
                    )
                    .options(selectinload(BankStatementLine.voucher_matches))
                    .order_by(BankStatementLine.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            locked_by_id = {row.id: row for row in locked_lines}
            line = locked_by_id.get(line_pk)
            if line is None:
                raise BankLineNotFoundError("finner ikke banklinjen")

            discovered_ids: set[int] = set()
            split_row = None
            sibling_line_ids = []
            pair_row = None
            paired_ids = []

            if line.match_kind == MATCH_SPLIT_VOUCHER:
                split_row = await db.scalar(
                    select(BankVoucherSplitLine).where(
                        BankVoucherSplitLine.company_id == company.id,
                        BankVoucherSplitLine.bank_line_id == line.id,
                    )
                )
                if split_row is not None:
                    sibling_line_ids = sorted(
                        {
                            int(sid)
                            for sid in await db.scalars(
                                select(BankVoucherSplitLine.bank_line_id).where(
                                    BankVoucherSplitLine.company_id == company.id,
                                    BankVoucherSplitLine.transaction_pk == split_row.transaction_pk,
                                )
                            )
                        }
                    )
                    discovered_ids.update(sibling_line_ids)
            elif line.match_kind == MATCH_INTERNAL_TRANSFER:
                pair_row = await db.scalar(
                    select(BankLineTransferPair).where(
                        BankLineTransferPair.company_id == company.id,
                        or_(
                            BankLineTransferPair.from_line_id == line.id,
                            BankLineTransferPair.to_line_id == line.id,
                        ),
                    )
                )
                if pair_row is not None:
                    paired_ids = sorted({int(pair_row.from_line_id), int(pair_row.to_line_id)})
                    discovered_ids.update(paired_ids)

            missing_ids = sorted(discovered_ids - set(locked_by_id))
            if not missing_ids:
                break
            ids_to_lock.update(missing_ids)
            if min(missing_ids) < max(locked_by_id):
                await sp.rollback()
                continue
            for extra in await db.scalars(
                select(BankStatementLine)
                .where(
                    BankStatementLine.company_id == company.id,
                    BankStatementLine.id.in_(missing_ids),
                )
                .options(selectinload(BankStatementLine.voucher_matches))
                .order_by(BankStatementLine.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            ):
                locked_by_id[extra.id] = extra
            break
    else:
        raise BankStatementConflictError(
            "avstemmingen på banklinjen ble endret samtidig. Prøv igjen"
        )

    assert line is not None  # noqa: S101 - guaranteed by loop exit above
    await _assert_line_period_open(
        db,
        company=company,
        on=line.booking_date,
        action="avstemmingen kan fjernes",
    )
    if line.match_kind == MATCH_SPLIT_VOUCHER and split_row is not None:
        siblings = [locked_by_id[sid] for sid in sibling_line_ids if sid in locked_by_id]
        for sibling in siblings:
            await _assert_line_period_open(
                db,
                company=company,
                on=sibling.booking_date,
                action="avstemmingen kan fjernes",
            )
        await db.execute(
            delete(BankVoucherSplitLine).where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.transaction_pk == split_row.transaction_pk,
            )
        )
        for sibling in siblings:
            sibling.match_kind = None
            sibling.matched_at = None
            sibling.matched_by_user_id = None
    if line.match_kind == MATCH_INTERNAL_TRANSFER and pair_row is not None:
        paired_lines = [locked_by_id[pid] for pid in paired_ids if pid in locked_by_id]
        for paired in paired_lines:
            await _assert_line_period_open(
                db,
                company=company,
                on=paired.booking_date,
                action="avstemmingen kan fjernes",
            )
        await db.execute(
            delete(BankLineTransferPair).where(
                BankLineTransferPair.company_id == company.id,
                BankLineTransferPair.id == pair_row.id,
            )
        )
        for paired in paired_lines:
            paired.match_kind = None
            paired.matched_at = None
            paired.matched_by_user_id = None
    line.transaction_pk = None
    line.transaction = None
    line.voucher_matches.clear()
    line.match_kind = None
    line.matched_at = None
    line.matched_by_user_id = None
    await db.flush()
    return line
