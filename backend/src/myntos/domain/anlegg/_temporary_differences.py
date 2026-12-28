"""Accounting vs. tax temporary differences report for fixed assets (midlertidige forskjeller).

Split out of :mod:`myntos.domain.anlegg.regnskapsmessig` to keep each module
focused and under the modularity limit. All symbols remain re-exported from
:mod:`myntos.domain.anlegg.regnskapsmessig`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import register, saldo
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.anlegg.rules import (
    ACCOUNTING_METHOD_LINEAR_MONTHLY,
    ACCOUNTING_METHOD_SALDO,
    COLLECTIVE,
    DEFERRED_TAX_RATE,
    PER_BUILDING,
    ZERO,
)
from myntos.domain.ledger.models import Company

if TYPE_CHECKING:
    from myntos.domain.anlegg.regnskapsmessig import AccountingEventView

_CENT = Decimal("0.01")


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
    from myntos.domain.anlegg.regnskapsmessig import (
        EVENT_LINEAR_MONTHLY,
        EVENT_WRITEDOWN,
        _event_view,
        _initial_accounting_basis,
        _load_events,
    )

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
