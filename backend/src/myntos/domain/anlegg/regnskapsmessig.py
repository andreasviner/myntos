"""Accounting depreciation (regnskapsmessig avskrivning), write-downs, and temporary differences.

Norwegian companies often depreciate assets on a straight-line monthly schedule
for financial accounting (regnskapsloven § 5-3) while skatteloven §§ 14-40 to
14-50 governs tax saldo depreciation. Impairment write-downs (nedskrivning,
regnskapsloven § 5-3 tredje ledd) likewise reduce the accounting carrying value
without changing the tax saldo.

This module keeps all three responsibilities clean, derived, and audit-safe:

1. **Monthly straight-line accounting depreciation** (``linear_monthly``):
   Computes exact ``Decimal`` monthly depreciation for assets configured with
   ``accounting_depreciation_method = "linear_monthly"``, posts balanced
   vouchers in journal ``AVSKR`` (``Dr 6000/6010/6015/6020 / Cr asset_account``),
   prevents duplicate posting per ``(asset_id, year, month)``, and reverses via
   :func:`myntos.domain.ledger.posting.build_reversal` with period-lock checks.
2. **Asset write-downs** (``nedskrivning``):
   Posts balanced ``AVSKR`` vouchers (``Dr 6050 / Cr asset_account``) with a
   mandatory written reason (regnskapsloven § 5-3), validates that the amount
   never drives carrying value below ``0.00``, leaves tax ``saldogruppe``
   figures untouched, and reverses cleanly with a written reason.
3. **Accounting vs. tax temporary differences** (``forskjeller``):
   Purely derived from :func:`myntos.domain.anlegg.saldo.specification` and
   posted :class:`~myntos.domain.anlegg.models.FixedAssetAccountingEvent` rows
   so it never drifts and can be consumed directly by deferred-tax reporting.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.anlegg import avskrivning, register, saldo
from myntos.domain.anlegg._temporary_differences import (
    _collective_allocation_weights,
    _initial_accounting_basis,
)
from myntos.domain.anlegg._temporary_differences import (
    temporary_differences as temporary_differences,
)
from myntos.domain.anlegg._writedown import (
    post_writedown as post_writedown,
)
from myntos.domain.anlegg._writedown import (
    reverse_writedown as reverse_writedown,
)
from myntos.domain.anlegg.errors import (
    AccountingEventNotFoundError,
    DepreciationExistsError,
    FixedAssetNotFoundError,
    InvalidFixedAssetError,
    NoDepreciationError,
)
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetAccountingEvent,
    FixedAssetDepreciation,
)
from myntos.domain.anlegg.rules import (
    ACCOUNTING_METHOD_LINEAR_MONTHLY,
    ACCOUNTING_METHOD_SALDO,
    COLLECTIVE,
    DEPRECIATION_ACCOUNT,
    PER_BUILDING,
    ZERO,
    Saldogruppe,
)
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import ACCOUNTING_DEPRECIATION_VOUCHER_TYPE
from myntos.domain.ledger.errors import (
    AlreadyReversedError,
    CompanyNotFoundError,
    InactiveAccountError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Transaction,
    TransactionLine,
)

EVENT_LINEAR_MONTHLY = "linear_monthly"
EVENT_WRITEDOWN = "nedskrivning"
_CENT = Decimal("0.01")
_MAX_REASON_LENGTH = 1000
_DESCRIPTION_LENGTH = 255


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _month_index(year: int, month: int) -> int:
    return year * 12 + (month - 1)


def _expense_account_for(asset: FixedAsset) -> str:
    group = Saldogruppe(asset.saldogruppe)
    return DEPRECIATION_ACCOUNT.get(group, "6015")


# --- Shapes ------------------------------------------------------------------------------


@dataclass(frozen=True)
class AccountingEventView:
    """One posted accounting depreciation or write-down event with voucher links."""

    id: int
    asset_id: int
    asset_description: str
    event_type: str
    event_date: date
    period_year: int
    period_month: int
    amount: Decimal
    expense_account_number: str
    asset_account_number: str
    reason: str | None
    voucher_id: int
    voucher_no: str
    reversed: bool
    reversal_voucher_id: int | None
    reversal_voucher_no: str | None
    reversal_reason: str | None
    created_at: datetime


@dataclass(frozen=True)
class MonthlyPreviewItem:
    """Planned or already-posted monthly straight-line depreciation for one asset."""

    asset_id: int
    description: str
    saldogruppe: str
    account_number: str
    expense_account_number: str
    useful_life_months: int
    remaining_months: int
    residual_value: Decimal
    carrying_value_before: Decimal
    amount: Decimal
    carrying_value_after: Decimal
    already_posted: bool
    posted_event_id: int | None
    posted_voucher_no: str | None


@dataclass(frozen=True)
class MonthlyPreview:
    """Preview of monthly straight-line depreciation across all eligible assets."""

    company_id: int
    year: int
    month: int
    voucher_date: date
    items: list[MonthlyPreviewItem]
    total_to_post: Decimal
    total_already_posted: Decimal
    events: list[AccountingEventView]


@dataclass(frozen=True)
class MonthlyPostResult:
    """Result of posting (or idempotently re-posting) monthly straight-line depreciation."""

    company_id: int
    year: int
    month: int
    already_posted: bool
    voucher_id: int
    voucher_no: str
    voucher_date: date
    total: Decimal
    events: list[AccountingEventView]


def _event_view(event: FixedAssetAccountingEvent) -> AccountingEventView:
    return AccountingEventView(
        id=event.id,
        asset_id=event.asset_id,
        asset_description=event.asset.description,
        event_type=event.event_type,
        event_date=event.event_date,
        period_year=event.period_year,
        period_month=event.period_month,
        amount=event.amount.quantize(_CENT),
        expense_account_number=event.expense_account_number,
        asset_account_number=event.asset_account_number,
        reason=event.reason,
        voucher_id=event.transaction_pk,
        voucher_no=event.transaction.transaction_id,
        reversed=event.reversal_transaction_pk is not None,
        reversal_voucher_id=event.reversal_transaction_pk,
        reversal_voucher_no=(
            event.reversal_transaction.transaction_id
            if event.reversal_transaction is not None
            else None
        ),
        reversal_reason=event.reversal_reason,
        created_at=event.created_at,
    )


async def get_event(
    db: AsyncSession,
    *,
    company: Company,
    event_id: int,
    event_type: str | None = None,
    asset_id: int | None = None,
    populate_existing: bool = False,
) -> FixedAssetAccountingEvent:
    """Load one accounting event inside ``company`` or raise 404."""
    if not register._is_valid_pg_int32(event_id) or (
        asset_id is not None and not register._is_valid_pg_int32(asset_id)
    ):
        raise AccountingEventNotFoundError(
            "finner ikke den regnskapsmessige avskrivnings- eller nedskrivningshendelsen"
        )
    query = (
        select(FixedAssetAccountingEvent)
        .where(
            FixedAssetAccountingEvent.id == event_id,
            FixedAssetAccountingEvent.company_id == company.id,
        )
        .options(
            selectinload(FixedAssetAccountingEvent.asset),
            selectinload(FixedAssetAccountingEvent.transaction),
            selectinload(FixedAssetAccountingEvent.reversal_transaction),
        )
    )
    if event_type is not None:
        query = query.where(FixedAssetAccountingEvent.event_type == event_type)
    if asset_id is not None:
        query = query.where(FixedAssetAccountingEvent.asset_id == asset_id)
    if populate_existing:
        query = query.execution_options(populate_existing=True)
    event = await db.scalar(query)
    if event is None:
        raise AccountingEventNotFoundError(
            "finner ikke den regnskapsmessige avskrivnings- eller nedskrivningshendelsen"
        )
    return event


async def _load_events(
    db: AsyncSession,
    company: Company,
    *,
    standing_only: bool = False,
    through_year: int | None = None,
    period_year: int | None = None,
    period_month: int | None = None,
    event_type: str | None = None,
    asset_id: int | None = None,
    populate_existing: bool = False,
) -> list[FixedAssetAccountingEvent]:
    query = (
        select(FixedAssetAccountingEvent)
        .where(FixedAssetAccountingEvent.company_id == company.id)
        .options(
            selectinload(FixedAssetAccountingEvent.asset),
            selectinload(FixedAssetAccountingEvent.transaction),
            selectinload(FixedAssetAccountingEvent.reversal_transaction),
        )
        .order_by(
            FixedAssetAccountingEvent.event_date.asc(),
            FixedAssetAccountingEvent.id.asc(),
        )
    )
    if standing_only:
        query = query.where(FixedAssetAccountingEvent.reversal_transaction_pk.is_(None))
    if through_year is not None:
        query = query.where(FixedAssetAccountingEvent.period_year <= through_year)
    if period_year is not None:
        query = query.where(FixedAssetAccountingEvent.period_year == period_year)
    if period_month is not None:
        query = query.where(FixedAssetAccountingEvent.period_month == period_month)
    if event_type is not None:
        query = query.where(FixedAssetAccountingEvent.event_type == event_type)
    if asset_id is not None:
        query = query.where(FixedAssetAccountingEvent.asset_id == asset_id)
    if populate_existing:
        query = query.execution_options(populate_existing=True)
    return list(await db.scalars(query))


# --- Carrying value calculation ----------------------------------------------------------


async def _posted_tax_depreciation_for_asset(
    db: AsyncSession, *, company: Company, asset: FixedAsset, as_of: date
) -> Decimal:
    """Cumulative posted annual tax depreciation attributable to ``asset`` up to ``as_of``."""
    max_year = as_of.year if as_of == date(as_of.year, 12, 31) else as_of.year - 1
    if max_year < asset.acquired_on.year:
        return ZERO
    key = saldo.saldo_key(asset)
    rows = list(
        await db.scalars(
            select(FixedAssetDepreciation)
            .join(Transaction, Transaction.id == FixedAssetDepreciation.transaction_pk)
            .where(
                FixedAssetDepreciation.company_id == company.id,
                FixedAssetDepreciation.saldo_key == key,
                FixedAssetDepreciation.kind == saldo.DEPRECIATION,
                FixedAssetDepreciation.year <= max_year,
                *saldo.standing_transaction_filter(),
            )
        )
    )
    if not rows:
        return ZERO
    group = Saldogruppe(asset.saldogruppe)
    if group not in COLLECTIVE | PER_BUILDING:
        return sum((r.amount for r in rows), ZERO).quantize(_CENT)

    # Collective or per-building saldo: allocate each posted year's tax
    # depreciation across active assets + residual unitemized opening saldo.
    all_assets = await register.list_assets(db, company=company)
    openings = await register.list_openings(db, company=company)
    start = await saldo.start_year(db, company)
    peers = [a for a in all_assets if saldo.saldo_key(a) == key]
    by_year: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for row in rows:
        by_year[row.year] += row.amount
    total_share = ZERO
    for dep_year, dep_amount in by_year.items():
        weights, active_peers = _collective_allocation_weights(
            peers, openings, saldo_key_str=key, year=dep_year, start_year=start
        )
        if not active_peers or all(a.id != asset.id for a in active_peers):
            continue
        shares = saldo.allocate(dep_amount, weights)
        total_share += shares.get(str(asset.id), ZERO)
    return total_share.quantize(_CENT)


async def carrying_value_on(
    db: AsyncSession,
    *,
    company: Company,
    asset: FixedAsset,
    as_of: date,
    populate_existing: bool = False,
) -> Decimal:
    """Posted accounting carrying value of ``asset`` as of ``as_of`` (never negative)."""
    initial = _initial_accounting_basis(asset)
    events = await _load_events(
        db,
        company,
        standing_only=True,
        asset_id=asset.id,
        populate_existing=populate_existing,
    )
    acct_reductions = sum(
        (ev.amount for ev in events if ev.event_date <= as_of),
        ZERO,
    )
    tax_dep = ZERO
    if asset.accounting_depreciation_method == ACCOUNTING_METHOD_SALDO:
        tax_dep = await _posted_tax_depreciation_for_asset(
            db, company=company, asset=asset, as_of=as_of
        )
    return max(initial - acct_reductions - tax_dep, ZERO).quantize(_CENT)


# --- Monthly straight-line accounting depreciation ---------------------------------------


async def preview_monthly(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    populate_existing: bool = False,
) -> MonthlyPreview:
    """Preview monthly straight-line accounting depreciation for ``(year, month)``."""
    period_locks.validate_year_month(year, month)
    voucher_date = _month_end(year, month)
    target_idx = _month_index(year, month)

    assets = await register.list_assets(db, company=company, populate_existing=populate_existing)
    linear_assets = [
        a
        for a in assets
        if a.accounting_depreciation_method == ACCOUNTING_METHOD_LINEAR_MONTHLY
        and a.useful_life_months is not None
        and a.useful_life_months > 0
    ]

    all_standing = await _load_events(
        db, company, standing_only=True, populate_existing=populate_existing
    )
    month_events = await _load_events(
        db,
        company,
        period_year=year,
        period_month=month,
        event_type=EVENT_LINEAR_MONTHLY,
        populate_existing=populate_existing,
    )

    standing_this_month: dict[int, FixedAssetAccountingEvent] = {}
    prior_dep_by_asset: dict[int, Decimal] = defaultdict(lambda: ZERO)
    all_other_dep_by_asset: dict[int, Decimal] = defaultdict(lambda: ZERO)
    writedowns_by_asset: dict[int, Decimal] = defaultdict(lambda: ZERO)
    all_writedowns_by_asset: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for ev in all_standing:
        if ev.event_type == EVENT_LINEAR_MONTHLY:
            ev_idx = _month_index(ev.period_year, ev.period_month)
            if ev_idx < target_idx:
                prior_dep_by_asset[ev.asset_id] += ev.amount
                all_other_dep_by_asset[ev.asset_id] += ev.amount
            elif ev_idx == target_idx:
                standing_this_month[ev.asset_id] = ev
            else:
                all_other_dep_by_asset[ev.asset_id] += ev.amount
        elif ev.event_type == EVENT_WRITEDOWN:
            all_writedowns_by_asset[ev.asset_id] += ev.amount
            if ev.event_date <= voucher_date:
                writedowns_by_asset[ev.asset_id] += ev.amount

    items: list[MonthlyPreviewItem] = []
    total_to_post = ZERO
    total_already_posted = ZERO

    for asset in linear_assets:
        life = asset.useful_life_months or 0
        start_date = asset.depreciation_start_date or asset.acquired_on
        start_idx = _month_index(start_date.year, start_date.month)
        if target_idx < start_idx:
            continue
        if (
            asset.disposed_on is not None
            and _month_index(asset.disposed_on.year, asset.disposed_on.month) < target_idx
        ):
            continue

        elapsed = target_idx - start_idx
        remaining_months = life - elapsed
        if remaining_months <= 0:
            continue

        initial = _initial_accounting_basis(asset)
        residual = asset.residual_value.quantize(_CENT)
        carrying_before = max(
            initial - prior_dep_by_asset[asset.id] - writedowns_by_asset[asset.id], ZERO
        ).quantize(_CENT)
        expense_acc = _expense_account_for(asset)

        existing = standing_this_month.get(asset.id)
        if existing is not None:
            amount = existing.amount.quantize(_CENT)
            carrying_after = max(carrying_before - amount, ZERO).quantize(_CENT)
            total_already_posted += amount
            items.append(
                MonthlyPreviewItem(
                    asset_id=asset.id,
                    description=asset.description,
                    saldogruppe=asset.saldogruppe,
                    account_number=asset.account_number,
                    expense_account_number=expense_acc,
                    useful_life_months=life,
                    remaining_months=remaining_months,
                    residual_value=residual,
                    carrying_value_before=carrying_before,
                    amount=amount,
                    carrying_value_after=carrying_after,
                    already_posted=True,
                    posted_event_id=existing.id,
                    posted_voucher_no=existing.transaction.transaction_id,
                )
            )
            continue

        depreciable_remaining = max(carrying_before - residual, ZERO).quantize(_CENT)
        # Also cap against all-time standing reductions (including later posted
        # months or write-downs) so out-of-order posting never over-depreciates
        # below residual value or drives carrying value negative.
        all_time_carrying = max(
            initial - all_other_dep_by_asset[asset.id] - all_writedowns_by_asset[asset.id], ZERO
        ).quantize(_CENT)
        all_time_depreciable = max(all_time_carrying - residual, ZERO).quantize(_CENT)
        effective_carrying = min(carrying_before, all_time_carrying)
        effective_depreciable = min(depreciable_remaining, all_time_depreciable)
        if effective_depreciable <= ZERO or effective_carrying <= ZERO:
            continue

        if remaining_months == 1:
            amount = min(effective_depreciable, effective_carrying).quantize(_CENT)
        else:
            raw_monthly = (depreciable_remaining / Decimal(remaining_months)).quantize(
                _CENT, rounding=ROUND_HALF_UP
            )
            amount = min(raw_monthly, effective_depreciable, effective_carrying).quantize(_CENT)

        if amount <= ZERO:
            continue

        carrying_after = max(carrying_before - amount, ZERO).quantize(_CENT)
        total_to_post += amount
        items.append(
            MonthlyPreviewItem(
                asset_id=asset.id,
                description=asset.description,
                saldogruppe=asset.saldogruppe,
                account_number=asset.account_number,
                expense_account_number=expense_acc,
                useful_life_months=life,
                remaining_months=remaining_months,
                residual_value=residual,
                carrying_value_before=carrying_before,
                amount=amount,
                carrying_value_after=carrying_after,
                already_posted=False,
                posted_event_id=None,
                posted_voucher_no=None,
            )
        )

    return MonthlyPreview(
        company_id=company.id,
        year=year,
        month=month,
        voucher_date=voucher_date,
        items=items,
        total_to_post=total_to_post.quantize(_CENT),
        total_already_posted=total_already_posted.quantize(_CENT),
        events=[_event_view(ev) for ev in month_events],
    )


async def post_monthly(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    asset_ids: Sequence[int] | None = None,
    created_by_user_id: int | None = None,
) -> MonthlyPostResult:
    """Post balanced ``AVSKR`` voucher for monthly straight-line depreciation.

    Idempotent for ``(year, month)``: if all eligible (or requested) assets
    already have standing depreciation posted for the month, returns the
    existing posted events with ``already_posted=True`` without creating a
    second voucher. Enforces open financial year and monthly period locks.
    """
    period_locks.validate_year_month(year, month)
    # Canonical anlegg lock order: Company -> FixedAsset (ASC) -> FinancialYear -> Journal.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    allowed_ids: set[int] | None = None
    if asset_ids is not None:
        if any(not register._is_valid_pg_int32(aid) for aid in asset_ids):
            raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")
        requested_ids = sorted({int(aid) for aid in asset_ids})
        if requested_ids:
            # Lock requested assets in ascending ID order before reading carrying
            # values (matching post_writedown: FixedAsset ASC -> Journal(AVSKR)).
            await db.execute(
                select(FixedAsset.id)
                .where(FixedAsset.company_id == company.id, FixedAsset.id.in_(requested_ids))
                .order_by(FixedAsset.id.asc())
                .with_for_update()
            )
        allowed_ids = set()
        for aid in dict.fromkeys(asset_ids):
            asset = await register.get_asset(
                db, company=company, asset_id=aid, populate_existing=True
            )
            allowed_ids.add(asset.id)
    else:
        # Lock all linear-monthly fixed assets for this company in ascending ID
        # order so concurrent post_monthly / post_writedown calls cannot read
        # stale carrying values and over-depreciate below residual value.
        await db.execute(
            select(FixedAsset.id)
            .where(
                FixedAsset.company_id == company.id,
                FixedAsset.accounting_depreciation_method == ACCOUNTING_METHOD_LINEAR_MONTHLY,
            )
            .order_by(FixedAsset.id.asc())
            .with_for_update()
        )

    voucher_date = _month_end(year, month)
    await ledger_service.ensure_financial_year(db, company, year, on=voucher_date)

    preview = await preview_monthly(
        db, company=company, year=year, month=month, populate_existing=True
    )
    selected = [
        item for item in preview.items if allowed_ids is None or item.asset_id in allowed_ids
    ]
    to_post = [item for item in selected if not item.already_posted and item.amount > ZERO]
    already = [item for item in selected if item.already_posted]

    if not to_post:
        if already:
            standing_events = [
                ev
                for ev in preview.events
                if not ev.reversed and (allowed_ids is None or ev.asset_id in allowed_ids)
            ]
            if standing_events:
                first = standing_events[0]
                return MonthlyPostResult(
                    company_id=company.id,
                    year=year,
                    month=month,
                    already_posted=True,
                    voucher_id=first.voucher_id,
                    voucher_no=first.voucher_no,
                    voucher_date=first.event_date,
                    total=sum((ev.amount for ev in standing_events), ZERO).quantize(_CENT),
                    events=standing_events,
                )
        raise NoDepreciationError(
            f"ingen driftsmidler har månedlig regnskapsmessig avskrivning å føre for "
            f"{year:04d}-{month:02d}"
        )

    from myntos.domain.ledger import kontoplan

    accounts: dict[str, Account] = {}
    needed_expense = sorted({item.expense_account_number for item in to_post})
    for number in needed_expense:
        expense_acc = await kontoplan.ensure_seeded_account(db, company=company, number=number)
        if not expense_acc.is_active:
            raise InactiveAccountError(
                f"konto {expense_acc.account_number} er deaktivert. "
                "Aktiver den i kontoplanen før bokføring"
            )
        accounts[number] = expense_acc
    needed_asset = sorted({item.account_number for item in to_post})
    for number in needed_asset:
        if number in accounts:
            continue
        account = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == number
            )
        )
        if account is None:
            raise InvalidFixedAssetError(f"konto {number} finnes ikke i kontoplanen for selskapet")
        if not account.is_active:
            raise InactiveAccountError(
                f"konto {account.account_number} er deaktivert. "
                "Aktiver den i kontoplanen før bokføring"
            )
        accounts[number] = account

    journal = await avskrivning._journal(db, company)
    period_label = f"{year:04d}-{month:02d}"
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, year),
        financial_year=year,
        period=month,
        transaction_date=voucher_date,
        gl_posting_date=voucher_date,
        description=f"Regnskapsmessig avskrivning {period_label}",
        voucher_type=ACCOUNTING_DEPRECIATION_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    tx_lines: list[TransactionLine] = []
    record_no = 1
    for item in to_post:
        line_text = f"Avskrivning {period_label}: {item.description}"[:_DESCRIPTION_LENGTH]
        tx_lines.append(
            TransactionLine(
                record_id=str(record_no),
                account=accounts[item.expense_account_number],
                description=line_text,
                debit=item.amount,
                credit=ZERO,
            )
        )
        record_no += 1
        tx_lines.append(
            TransactionLine(
                record_id=str(record_no),
                account=accounts[item.account_number],
                description=line_text,
                debit=ZERO,
                credit=item.amount,
            )
        )
        record_no += 1
    transaction.lines = tx_lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    created_events: list[FixedAssetAccountingEvent] = []
    for item in to_post:
        ev = FixedAssetAccountingEvent(
            company_id=company.id,
            asset_id=item.asset_id,
            event_type=EVENT_LINEAR_MONTHLY,
            event_date=voucher_date,
            period_year=year,
            period_month=month,
            amount=item.amount,
            expense_account_number=item.expense_account_number,
            asset_account_number=item.account_number,
            reason=None,
            transaction_pk=transaction.id,
            created_by_user_id=created_by_user_id,
        )
        db.add(ev)
        created_events.append(ev)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DepreciationExistsError(
            f"månedlig regnskapsmessig avskrivning for {period_label} ble ført samtidig"
        ) from error

    loaded = [await get_event(db, company=company, event_id=ev.id) for ev in created_events]
    return MonthlyPostResult(
        company_id=company.id,
        year=year,
        month=month,
        already_posted=False,
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        voucher_date=voucher_date,
        total=sum((item.amount for item in to_post), ZERO).quantize(_CENT),
        events=[_event_view(ev) for ev in loaded],
    )


async def reverse_monthly(
    db: AsyncSession,
    *,
    company: Company,
    event_id: int,
    reason: str | None = None,
    created_by_user_id: int | None = None,
) -> tuple[Transaction, list[AccountingEventView]]:
    """Reverse a posted monthly straight-line depreciation voucher and its linked event(s)."""
    # Canonical anlegg lock order: Company -> FixedAsset (ASC) ->
    # FixedAssetAccountingEvent (ASC) -> FinancialYear -> Journal.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    register._reject_control_chars(reason, multiline=True)
    event = await get_event(
        db,
        company=company,
        event_id=event_id,
        event_type=EVENT_LINEAR_MONTHLY,
        populate_existing=True,
    )
    # Canonical lock order matching post_monthly: FixedAsset (ASC) -> FixedAssetAccountingEvent
    # (ASC) -> FinancialYear -> Journal so concurrent post_monthly / reverse_monthly serialize.
    sibling_asset_ids = sorted(
        {
            int(aid)
            for aid in await db.scalars(
                select(FixedAssetAccountingEvent.asset_id).where(
                    FixedAssetAccountingEvent.company_id == company.id,
                    FixedAssetAccountingEvent.transaction_pk == event.transaction_pk,
                )
            )
        }
    )
    if sibling_asset_ids:
        await db.execute(
            select(FixedAsset.id)
            .where(FixedAsset.company_id == company.id, FixedAsset.id.in_(sibling_asset_ids))
            .order_by(FixedAsset.id.asc())
            .with_for_update()
        )
    # Lock all sibling events of the voucher in deterministic order before checking
    # reversal state so concurrent reversals of the same or sibling events serialize.
    siblings = list(
        await db.scalars(
            select(FixedAssetAccountingEvent)
            .where(
                FixedAssetAccountingEvent.company_id == company.id,
                FixedAssetAccountingEvent.transaction_pk == event.transaction_pk,
            )
            .options(
                selectinload(FixedAssetAccountingEvent.asset),
                selectinload(FixedAssetAccountingEvent.transaction),
                selectinload(FixedAssetAccountingEvent.reversal_transaction),
            )
            .order_by(FixedAssetAccountingEvent.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if any(row.reversal_transaction_pk is not None for row in siblings):
        raise AlreadyReversedError("denne regnskapsmessige avskrivningen er allerede reversert")

    cleaned_reason = (reason or "").strip() or None
    if cleaned_reason is not None and len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidFixedAssetError(f"begrunnelsen kan ha høyst {_MAX_REASON_LENGTH} tegn")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=event.transaction_pk
    )
    await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )

    desc = f"Reversering av regnskapsmessig avskrivning {original.transaction_id}"
    if cleaned_reason:
        desc = f"{desc}: {cleaned_reason}"
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, original.financial_year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=original.financial_year,
        description=desc[:_DESCRIPTION_LENGTH],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()

    for row in siblings:
        row.reversal_transaction_pk = reversal.id
        row.reversal_transaction = reversal
        row.reversal_reason = cleaned_reason
    await db.flush()
    return reversal, [_event_view(row) for row in siblings]
