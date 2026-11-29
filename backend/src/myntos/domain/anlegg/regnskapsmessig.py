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
from myntos.domain.anlegg.errors import (
    AccountingEventNotFoundError,
    DepreciationExistsError,
    InvalidFixedAssetError,
    NoDepreciationError,
    RegisterYearClosedError,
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
    DEFERRED_TAX_RATE,
    DEPRECIATION_ACCOUNT,
    PER_BUILDING,
    WRITEDOWN_ACCOUNT,
    ZERO,
    Saldogruppe,
)
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    ACCOUNTING_DEPRECIATION_VOUCHER_TYPE,
    WRITEDOWN_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import AlreadyReversedError, InvalidPeriodMonthError
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Transaction,
    TransactionLine,
)

EVENT_LINEAR_MONTHLY = "linear_monthly"
EVENT_WRITEDOWN = "nedskrivning"
_CENT = Decimal("0.01")
_MAX_REASON_LENGTH = 1000
_DESCRIPTION_LENGTH = 255


def _kroner(value: Decimal) -> str:
    return f"{value.quantize(_CENT):,.2f}".replace(",", " ").replace(".", ",")


def _validate_ym(year: int, month: int) -> None:
    if not 2000 <= year <= 2100:
        raise InvalidPeriodMonthError(f"året {year} er utenfor gyldig område (2000-2100)")
    if not 1 <= month <= 12:
        raise InvalidPeriodMonthError(f"måneden må være mellom 1 og 12, ikke {month}")


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _month_index(year: int, month: int) -> int:
    return year * 12 + (month - 1)


def _initial_accounting_basis(asset: FixedAsset) -> Decimal:
    if asset.opening_value is not None and asset.opening_year is not None:
        return asset.opening_value.quantize(_CENT)
    return max(asset.cost - saldo.grant_deducted(asset), ZERO).quantize(_CENT)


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


@dataclass(frozen=True)
class AssetTemporaryDifference:
    """Per-asset (or unallocated collective saldo) accounting vs. tax comparison."""

    asset_id: int | None
    description: str
    saldogruppe: str
    saldo_key: str
    account_number: str | None
    accounting_method: str
    accounting_value: Decimal
    tax_value: Decimal
    temporary_difference: Decimal
    accounting_depreciation_year: Decimal
    tax_depreciation_year: Decimal
    writedowns_year: Decimal
    cumulative_writedowns: Decimal


@dataclass(frozen=True)
class TemporaryDifferencesReport:
    """Full accounting-vs-tax temporary differences specification for one year."""

    company_id: int
    year: int
    tax_posted: bool
    items: list[AssetTemporaryDifference]
    total_accounting_value: Decimal
    total_tax_value: Decimal
    total_temporary_difference: Decimal
    total_accounting_depreciation_year: Decimal
    total_tax_depreciation_year: Decimal
    total_writedowns_year: Decimal
    deferred_tax_rate: Decimal
    estimated_deferred_tax: Decimal
    writedowns: list[AccountingEventView]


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
) -> FixedAssetAccountingEvent:
    """Load one accounting event inside ``company`` or raise 404."""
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
    # depreciation across active assets in that saldo proportionally by net cost.
    all_assets = await register.list_assets(db, company=company)
    peers = [a for a in all_assets if saldo.saldo_key(a) == key]
    by_year: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for row in rows:
        by_year[row.year] += row.amount
    total_share = ZERO
    for dep_year, dep_amount in by_year.items():
        active_peers = [
            a
            for a in peers
            if a.acquired_on.year <= dep_year
            and (a.disposed_on is None or a.disposed_on.year > dep_year)
        ]
        if not active_peers or all(a.id != asset.id for a in active_peers):
            continue
        weights = {str(a.id): _initial_accounting_basis(a) for a in active_peers}
        shares = saldo.allocate(dep_amount, weights)
        total_share += shares.get(str(asset.id), ZERO)
    return total_share.quantize(_CENT)


async def carrying_value_on(
    db: AsyncSession, *, company: Company, asset: FixedAsset, as_of: date
) -> Decimal:
    """Posted accounting carrying value of ``asset`` as of ``as_of`` (never negative)."""
    initial = _initial_accounting_basis(asset)
    events = await _load_events(db, company, standing_only=True, asset_id=asset.id)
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
    db: AsyncSession, *, company: Company, year: int, month: int
) -> MonthlyPreview:
    """Preview monthly straight-line accounting depreciation for ``(year, month)``."""
    _validate_ym(year, month)
    voucher_date = _month_end(year, month)
    target_idx = _month_index(year, month)

    assets = await register.list_assets(db, company=company)
    linear_assets = [
        a
        for a in assets
        if a.accounting_depreciation_method == ACCOUNTING_METHOD_LINEAR_MONTHLY
        and a.useful_life_months is not None
        and a.useful_life_months > 0
    ]

    all_standing = await _load_events(db, company, standing_only=True)
    month_events = await _load_events(
        db,
        company,
        period_year=year,
        period_month=month,
        event_type=EVENT_LINEAR_MONTHLY,
    )

    standing_this_month: dict[int, FixedAssetAccountingEvent] = {}
    prior_dep_by_asset: dict[int, Decimal] = defaultdict(lambda: ZERO)
    writedowns_by_asset: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for ev in all_standing:
        if ev.event_type == EVENT_LINEAR_MONTHLY:
            ev_idx = _month_index(ev.period_year, ev.period_month)
            if ev_idx < target_idx:
                prior_dep_by_asset[ev.asset_id] += ev.amount
            elif ev_idx == target_idx:
                standing_this_month[ev.asset_id] = ev
        elif ev.event_type == EVENT_WRITEDOWN and ev.event_date <= voucher_date:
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
        if depreciable_remaining <= ZERO or carrying_before <= ZERO:
            continue

        if remaining_months == 1:
            amount = min(depreciable_remaining, carrying_before).quantize(_CENT)
        else:
            raw_monthly = (depreciable_remaining / Decimal(remaining_months)).quantize(
                _CENT, rounding=ROUND_HALF_UP
            )
            amount = min(raw_monthly, depreciable_remaining, carrying_before).quantize(_CENT)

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
    _validate_ym(year, month)
    allowed_ids: set[int] | None = None
    if asset_ids is not None:
        allowed_ids = set()
        for aid in dict.fromkeys(asset_ids):
            asset = await register.get_asset(db, company=company, asset_id=aid)
            allowed_ids.add(asset.id)

    voucher_date = _month_end(year, month)
    await ledger_service.ensure_financial_year(db, company, year, on=voucher_date)

    preview = await preview_monthly(db, company=company, year=year, month=month)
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
        accounts[number] = await kontoplan.ensure_seeded_account(db, company=company, number=number)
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
    event = await get_event(db, company=company, event_id=event_id, event_type=EVENT_LINEAR_MONTHLY)
    if event.reversal_transaction_pk is not None:
        raise AlreadyReversedError("denne regnskapsmessige avskrivningen er allerede reversert")

    cleaned_reason = (reason or "").strip() or None
    if cleaned_reason is not None and len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidFixedAssetError(f"begrunnelsen kan ha høyst {_MAX_REASON_LENGTH} tegn")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=event.transaction_pk
    )
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == original.financial_year,
        )
    )
    if fy is not None and fy.closed_at is not None:
        raise RegisterYearClosedError(
            f"regnskapsåret {original.financial_year} er avsluttet. "
            "Gjenåpne året under Årsavslutning først"
        )
    await period_locks.require_period_open(db, company=company, on=original.gl_posting_date)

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

    siblings = list(
        await db.scalars(
            select(FixedAssetAccountingEvent)
            .where(
                FixedAssetAccountingEvent.company_id == company.id,
                FixedAssetAccountingEvent.transaction_pk == original.id,
            )
            .options(
                selectinload(FixedAssetAccountingEvent.asset),
                selectinload(FixedAssetAccountingEvent.transaction),
                selectinload(FixedAssetAccountingEvent.reversal_transaction),
            )
            .order_by(FixedAssetAccountingEvent.id.asc())
        )
    )
    for row in siblings:
        row.reversal_transaction_pk = reversal.id
        row.reversal_transaction = reversal
        row.reversal_reason = cleaned_reason
    await db.flush()
    return reversal, [_event_view(row) for row in siblings]


# --- Asset write-downs (nedskrivning, regnskapsloven § 5-3) ------------------------------


async def post_writedown(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    event_date: date,
    amount: Decimal,
    reason: str,
    created_by_user_id: int | None = None,
) -> AccountingEventView:
    """Post an impairment write-down (nedskrivning) on one fixed asset.

    Debits ``6050`` (auto-created on demand from ``chart.ANLEGG_ACCOUNTS``) and
    credits ``asset.account_number`` in journal ``AVSKR``. Leaves tax
    ``saldogruppe`` figures untouched per Norwegian tax law.
    """
    asset = await register.get_asset(db, company=company, asset_id=asset_id)
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise InvalidFixedAssetError(
            "oppgi en skriftlig årsak til verdifallet for nedskrivningen (regnskapsloven § 5-3)"
        )
    if len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidFixedAssetError(f"begrunnelsen kan ha høyst {_MAX_REASON_LENGTH} tegn")
    checked_amount = register._money(amount, "nedskrivningsbeløpet")
    if checked_amount <= ZERO:
        raise InvalidFixedAssetError("nedskrivningsbeløpet må være større enn null")
    if event_date < asset.acquired_on:
        raise InvalidFixedAssetError(
            "nedskrivningsdatoen kan ikke være før driftsmidlet ble levert"
        )
    if asset.disposed_on is not None and event_date > asset.disposed_on:
        raise InvalidFixedAssetError(
            "nedskrivningsdatoen kan ikke være etter at driftsmidlet hadde avgang"
        )

    await ledger_service.ensure_financial_year(db, company, event_date.year, on=event_date)

    current_carrying = await carrying_value_on(db, company=company, asset=asset, as_of=event_date)
    if checked_amount > current_carrying:
        raise InvalidFixedAssetError(
            f"nedskrivningen ({_kroner(checked_amount)} kr) overstiger bokført "
            f"regnskapsmessig verdi ({_kroner(current_carrying)} kr). Et driftsmiddel kan ikke "
            "nedskrives under 0,00 kr"
        )

    from myntos.domain.ledger import kontoplan

    expense_account = await kontoplan.ensure_seeded_account(
        db, company=company, number=WRITEDOWN_ACCOUNT
    )
    asset_account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == asset.account_number
        )
    )
    if asset_account is None:
        raise InvalidFixedAssetError(
            f"konto {asset.account_number} finnes ikke i kontoplanen for selskapet"
        )

    journal = await avskrivning._journal(db, company)
    description = f"Nedskrivning {asset.description}: {cleaned_reason}"[:_DESCRIPTION_LENGTH]
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, event_date.year),
        financial_year=event_date.year,
        period=event_date.month,
        transaction_date=event_date,
        gl_posting_date=event_date,
        description=description,
        voucher_type=WRITEDOWN_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = [
        TransactionLine(
            record_id="1",
            account=expense_account,
            description=description,
            debit=checked_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=asset_account,
            description=description,
            debit=ZERO,
            credit=checked_amount,
        ),
    ]
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    ev = FixedAssetAccountingEvent(
        company_id=company.id,
        asset_id=asset.id,
        event_type=EVENT_WRITEDOWN,
        event_date=event_date,
        period_year=event_date.year,
        period_month=event_date.month,
        amount=checked_amount,
        expense_account_number=WRITEDOWN_ACCOUNT,
        asset_account_number=asset.account_number,
        reason=cleaned_reason,
        transaction_pk=transaction.id,
        created_by_user_id=created_by_user_id,
    )
    db.add(ev)
    await db.flush()
    loaded = await get_event(db, company=company, event_id=ev.id)
    return _event_view(loaded)


async def reverse_writedown(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    event_id: int,
    reason: str,
    created_by_user_id: int | None = None,
) -> tuple[Transaction, AccountingEventView]:
    """Reverse a posted impairment write-down on ``asset_id`` with a written reason."""
    asset = await register.get_asset(db, company=company, asset_id=asset_id)
    event = await get_event(
        db,
        company=company,
        event_id=event_id,
        event_type=EVENT_WRITEDOWN,
        asset_id=asset.id,
    )
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise InvalidFixedAssetError(
            "oppgi en skriftlig begrunnelse for reversering av nedskrivningen"
        )
    if len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidFixedAssetError(f"begrunnelsen kan ha høyst {_MAX_REASON_LENGTH} tegn")
    if event.reversal_transaction_pk is not None:
        raise AlreadyReversedError("denne nedskrivningen er allerede reversert")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=event.transaction_pk
    )
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == original.financial_year,
        )
    )
    if fy is not None and fy.closed_at is not None:
        raise RegisterYearClosedError(
            f"regnskapsåret {original.financial_year} er avsluttet. "
            "Gjenåpne året under Årsavslutning først"
        )
    await period_locks.require_period_open(db, company=company, on=original.gl_posting_date)

    desc = (
        f"Reversering av nedskrivning {original.transaction_id} ({asset.description}): "
        f"{cleaned_reason}"
    )[:_DESCRIPTION_LENGTH]
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, original.financial_year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=original.financial_year,
        description=desc,
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()

    event.reversal_transaction_pk = reversal.id
    event.reversal_transaction = reversal
    event.reversal_reason = cleaned_reason
    await db.flush()
    return reversal, _event_view(event)


# --- Accounting vs. tax temporary differences (midlertidige forskjeller) -----------------


def _allocate_signed(amount: Decimal, weights: dict[str, Decimal]) -> dict[str, Decimal]:
    """Allocate a positive or negative ``amount`` across positive ``weights`` to the øre."""
    if amount == ZERO or not weights:
        return {}
    if amount > ZERO:
        return saldo.allocate(amount, weights)
    negated = saldo.allocate(-amount, weights)
    return {k: -v for k, v in negated.items()}


async def temporary_differences(
    db: AsyncSession, *, company: Company, year: int
) -> TemporaryDifferencesReport:
    """Derive accounting vs. tax values and temporary differences for ``year``.

    Purely derived from :func:`saldo.specification` and posted
    :class:`FixedAssetAccountingEvent` rows. Positive ``temporary_difference``
    means ``accounting_value > tax_value`` (taxable temporary difference,
    deferred tax liability basis); negative means ``accounting_value < tax_value``
    (deductible temporary difference, deferred tax asset basis).
    """
    spec = await saldo.specification(db, company=company, year=year)
    assets = [
        a for a in await register.list_assets(db, company=company) if a.acquired_on.year <= year
    ]
    standing_events = await _load_events(db, company, standing_only=True, through_year=year)
    year_writedowns_all = await _load_events(
        db, company, period_year=year, event_type=EVENT_WRITEDOWN
    )

    cum_linear: dict[int, Decimal] = defaultdict(lambda: ZERO)
    year_linear: dict[int, Decimal] = defaultdict(lambda: ZERO)
    cum_wd: dict[int, Decimal] = defaultdict(lambda: ZERO)
    year_wd: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for ev in standing_events:
        if ev.event_type == EVENT_LINEAR_MONTHLY:
            cum_linear[ev.asset_id] += ev.amount
            if ev.period_year == year:
                year_linear[ev.asset_id] += ev.amount
        elif ev.event_type == EVENT_WRITEDOWN:
            cum_wd[ev.asset_id] += ev.amount
            if ev.period_year == year:
                year_wd[ev.asset_id] += ev.amount

    saldi_by_key = {s.key: s for s in spec.saldi}
    assets_by_key: dict[str, list[FixedAsset]] = defaultdict(list)
    for asset in assets:
        assets_by_key[saldo.saldo_key(asset)].append(asset)

    # Allocate collective / per-building tax saldi across active assets in that saldo
    # so the sum of per-asset tax values and tax depreciation matches saldo.specification
    # to the exact øre.
    tax_val_by_asset: dict[int, Decimal] = {}
    tax_dep_by_asset: dict[int, Decimal] = {}
    unallocated_saldi: list[saldo.SaldoYear] = []

    for s_key, s_year in saldi_by_key.items():
        group = s_year.saldogruppe
        group_assets = assets_by_key.get(s_key, [])
        if group not in COLLECTIVE | PER_BUILDING:
            for a in group_assets:
                tax_val_by_asset[a.id] = s_year.closing.quantize(_CENT)
                tax_dep_by_asset[a.id] = s_year.depreciation.quantize(_CENT)
            if not group_assets and (s_year.closing != ZERO or s_year.depreciation != ZERO):
                unallocated_saldi.append(s_year)
            continue

        active_in_group = [
            a for a in group_assets if a.disposed_on is None or a.disposed_on.year > year
        ]
        if active_in_group:
            weights = {str(a.id): _initial_accounting_basis(a) for a in active_in_group}
            val_shares = _allocate_signed(s_year.closing, weights)
            dep_shares = _allocate_signed(s_year.depreciation, weights)
            for a in active_in_group:
                tax_val_by_asset[a.id] = val_shares.get(str(a.id), ZERO).quantize(_CENT)
                tax_dep_by_asset[a.id] = dep_shares.get(str(a.id), ZERO).quantize(_CENT)
        elif s_year.closing != ZERO or s_year.depreciation != ZERO:
            unallocated_saldi.append(s_year)

    items: list[AssetTemporaryDifference] = []
    for asset in assets:
        s_key = saldo.saldo_key(asset)
        disposed = asset.disposed_on is not None and asset.disposed_on.year <= year
        tax_val = tax_val_by_asset.get(asset.id, ZERO).quantize(_CENT)
        tax_dep = tax_dep_by_asset.get(asset.id, ZERO).quantize(_CENT)
        wd_year = year_wd[asset.id].quantize(_CENT)
        wd_cum = cum_wd[asset.id].quantize(_CENT)

        if disposed:
            acct_val = ZERO
            acct_dep = (
                year_linear[asset.id].quantize(_CENT)
                if asset.accounting_depreciation_method == ACCOUNTING_METHOD_LINEAR_MONTHLY
                else tax_dep
            )
        elif asset.accounting_depreciation_method == ACCOUNTING_METHOD_LINEAR_MONTHLY:
            initial = _initial_accounting_basis(asset)
            acct_val = max(initial - cum_linear[asset.id] - wd_cum, ZERO).quantize(_CENT)
            acct_dep = year_linear[asset.id].quantize(_CENT)
        else:
            acct_dep = tax_dep
            acct_val = max(tax_val - wd_cum, ZERO).quantize(_CENT)

        # Skip assets disposed in an earlier year with zero figures in this year.
        if (
            disposed
            and asset.disposed_on is not None
            and asset.disposed_on.year < year
            and acct_val == ZERO
            and tax_val == ZERO
            and acct_dep == ZERO
            and tax_dep == ZERO
            and wd_year == ZERO
        ):
            continue

        temp_diff = (acct_val - tax_val).quantize(_CENT)
        items.append(
            AssetTemporaryDifference(
                asset_id=asset.id,
                description=asset.description,
                saldogruppe=asset.saldogruppe,
                saldo_key=s_key,
                account_number=asset.account_number,
                accounting_method=asset.accounting_depreciation_method,
                accounting_value=acct_val,
                tax_value=tax_val,
                temporary_difference=temp_diff,
                accounting_depreciation_year=acct_dep,
                tax_depreciation_year=tax_dep,
                writedowns_year=wd_year,
                cumulative_writedowns=wd_cum,
            )
        )

    for s_year in unallocated_saldi:
        # Unallocated collective opening saldo or residual negative saldo after disposal:
        # Positive opening saldo follows tax saldo in accounting; negative saldo has 0
        # book value and therefore surfaces as a taxable temporary difference (+abs(closing)).
        acct_val = s_year.closing.quantize(_CENT) if s_year.closing > ZERO else ZERO
        tax_val = s_year.closing.quantize(_CENT)
        tax_dep = s_year.depreciation.quantize(_CENT)
        acct_acc = s_year.accounts[0].account_number if s_year.accounts else None
        items.append(
            AssetTemporaryDifference(
                asset_id=None,
                description=s_year.label,
                saldogruppe=s_year.saldogruppe.value,
                saldo_key=s_year.key,
                account_number=acct_acc,
                accounting_method=ACCOUNTING_METHOD_SALDO,
                accounting_value=acct_val,
                tax_value=tax_val,
                temporary_difference=(acct_val - tax_val).quantize(_CENT),
                accounting_depreciation_year=tax_dep,
                tax_depreciation_year=tax_dep,
                writedowns_year=ZERO,
                cumulative_writedowns=ZERO,
            )
        )

    total_acct = sum((i.accounting_value for i in items), ZERO).quantize(_CENT)
    total_tax = sum((i.tax_value for i in items), ZERO).quantize(_CENT)
    total_diff = (total_acct - total_tax).quantize(_CENT)
    total_acct_dep = sum((i.accounting_depreciation_year for i in items), ZERO).quantize(_CENT)
    total_tax_dep = sum((i.tax_depreciation_year for i in items), ZERO).quantize(_CENT)
    total_wd_year = sum((i.writedowns_year for i in items), ZERO).quantize(_CENT)
    est_deferred_tax = (total_diff * DEFERRED_TAX_RATE).quantize(_CENT, rounding=ROUND_HALF_UP)

    return TemporaryDifferencesReport(
        company_id=company.id,
        year=year,
        tax_posted=spec.posted,
        items=items,
        total_accounting_value=total_acct,
        total_tax_value=total_tax,
        total_temporary_difference=total_diff,
        total_accounting_depreciation_year=total_acct_dep,
        total_tax_depreciation_year=total_tax_dep,
        total_writedowns_year=total_wd_year,
        deferred_tax_rate=DEFERRED_TAX_RATE,
        estimated_deferred_tax=est_deferred_tax,
        writedowns=[_event_view(ev) for ev in year_writedowns_all],
    )
