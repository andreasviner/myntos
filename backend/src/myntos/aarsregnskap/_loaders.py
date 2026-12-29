"""Database data loaders for årsregnskap (RR-0002) computation.

Extracted from :mod:`myntos.aarsregnskap.service` to keep ledger, shareholder,
fixed-asset, and Enhetsregisteret snapshot loading cleanly separated from
draft/filing persistence. Every query is scoped to ``company.id``.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.compute import (
    FixedAssetNoteSummary,
    LedgerAccountBalance,
    ShareholderSummary,
    round_kr,
)
from myntos.aksjonaer import compute as aksjonaer_compute
from myntos.aksjonaer import service as aksjonaer_service
from myntos.domain.anlegg import _temporary_differences as anlegg_temp_diff
from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetAccountingEvent,
    FixedAssetDepreciation,
    FixedAssetOpening,
)
from myntos.domain.anlegg.rules import (
    ACCOUNTING_METHOD_LINEAR_MONTHLY,
    COLLECTIVE,
    PER_BUILDING,
    SALE_REDUCES_SALDO,
    Saldogruppe,
)
from myntos.domain.anlegg.saldo import standing_transaction_filter
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)


async def _ledger_balances(
    db: AsyncSession,
    company: Company,
    *,
    year: int | None = None,
    up_to: int | None = None,
) -> list[LedgerAccountBalance]:
    query = (
        select(
            Account.account_number,
            Account.description,
            Account.account_type,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
        )
        .group_by(Account.id, Account.account_number, Account.description, Account.account_type)
    )
    if year is not None:
        query = query.where(Transaction.financial_year == year)
    if up_to is not None:
        query = query.where(Transaction.financial_year <= up_to)

    rows = await db.execute(query)
    out: list[LedgerAccountBalance] = []
    for number, desc, acc_type, debit, credit in rows:
        net = Decimal(str(debit)) - Decimal(str(credit))
        if net != Decimal("0"):
            out.append(
                LedgerAccountBalance(
                    account_number=number,
                    description=desc,
                    account_type=acc_type,
                    net=net,
                )
            )
    return out


async def _load_shareholder_summary(
    db: AsyncSession, company: Company, year: int
) -> tuple[list[ShareholderSummary], int | None, Decimal | None]:
    classes = await aksjonaer_service.list_share_classes(db, company)
    if not classes:
        return [], None, None
    holders = await aksjonaer_service.list_shareholders(db, company)
    computed = aksjonaer_compute.compute_year(
        company=company,
        year=year,
        share_classes=classes,
        shareholders=holders,
        ledger_share_capital=None,
    )
    active_classes = [cls for cls in computed.classes if cls.closing.shares > 0]
    total_shares = sum(cls.closing.shares for cls in active_classes)
    total_capital = sum((cls.closing.share_capital for cls in active_classes), Decimal("0"))
    distinct_pars = {
        cls.closing.par_value for cls in active_classes if cls.closing.par_value > Decimal("0")
    }
    par_value: Decimal | None = next(iter(distinct_pars)) if len(distinct_pars) == 1 else None
    multi_class = len(active_classes) > 1

    summaries: list[ShareholderSummary] = []
    for cls in active_classes:
        for sh in cls.shareholders:
            if sh.closing_shares <= 0:
                continue
            if multi_class:
                if total_capital > Decimal("0") and cls.closing.par_value > Decimal("0"):
                    pct = (
                        Decimal(sh.closing_shares)
                        * cls.closing.par_value
                        / total_capital
                        * Decimal("100")
                    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                elif total_shares > 0:
                    pct = (
                        Decimal(sh.closing_shares) / Decimal(total_shares) * Decimal("100")
                    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                else:
                    pct = Decimal("0.00")
            else:
                pct = sh.ownership_percent
            summaries.append(
                ShareholderSummary(
                    name=sh.shareholder.name,
                    shares=sh.closing_shares,
                    ownership_percent=pct,
                    share_class=cls.share_class.name,
                )
            )
    summaries.sort(key=lambda s: (-s.shares, s.share_class, s.name))
    return summaries, (total_shares if total_shares > 0 else None), par_value


def _gl_depreciation_for_row(
    dep: FixedAssetDepreciation,
    *,
    assets: Sequence[FixedAsset],
    openings: Sequence[FixedAssetOpening],
    linear_asset_ids: set[int],
    linear_individual_keys: set[str],
    start_year: int | None,
) -> Decimal:
    """Portion of a ``FixedAssetDepreciation`` row that was booked in GL.

    ``avskrivning.post()`` records full tax depreciation in
    ``FixedAssetDepreciation``, while ``avskrivning._lines()`` omits the share
    belonging to ``linear_monthly`` assets (already booked monthly via
    ``FixedAssetAccountingEvent``). Reusing ``_collective_allocation_weights``
    keeps Note 4 depreciation and carrying value in exact parity with the GL.
    """
    if dep.kind != anlegg_saldo.DEPRECIATION:
        return -dep.amount
    if not linear_asset_ids:
        return dep.amount
    group = Saldogruppe(dep.saldogruppe)
    if group not in COLLECTIVE | PER_BUILDING:
        return Decimal("0") if dep.saldo_key in linear_individual_keys else dep.amount
    weights, active = anlegg_temp_diff._collective_allocation_weights(
        assets,
        openings,
        saldo_key_str=dep.saldo_key,
        year=dep.year,
        start_year=start_year,
        account_number=dep.account_number,
    )
    linear_in_share = {str(a.id) for a in active if a.id in linear_asset_ids}
    if not linear_in_share:
        return dep.amount
    if not weights:
        return Decimal("0") if len(linear_in_share) == len(active) else dep.amount
    shares = anlegg_saldo.allocate(dep.amount, weights)
    return sum(
        (amt for key, amt in shares.items() if key not in linear_in_share),
        Decimal("0"),
    ).quantize(Decimal("0.01"))


async def _load_fixed_asset_summary(
    db: AsyncSession, company: Company, year: int
) -> FixedAssetNoteSummary:
    assets = list(await db.scalars(select(FixedAsset).where(FixedAsset.company_id == company.id)))
    openings = list(
        await db.scalars(
            select(FixedAssetOpening).where(
                FixedAssetOpening.company_id == company.id,
                FixedAssetOpening.year <= year,
            )
        )
    )
    if not assets and not openings:
        return FixedAssetNoteSummary()

    depreciations = list(
        await db.scalars(
            select(FixedAssetDepreciation)
            .join(Transaction, Transaction.id == FixedAssetDepreciation.transaction_pk)
            .where(
                FixedAssetDepreciation.company_id == company.id,
                FixedAssetDepreciation.year <= year,
                FixedAssetDepreciation.kind.in_(
                    (anlegg_saldo.DEPRECIATION, anlegg_saldo.NEGATIVE_SALDO)
                ),
                *standing_transaction_filter(),
            )
        )
    )
    accounting_events = list(
        await db.scalars(
            select(FixedAssetAccountingEvent).where(
                FixedAssetAccountingEvent.company_id == company.id,
                FixedAssetAccountingEvent.period_year <= year,
                FixedAssetAccountingEvent.reversal_transaction_pk.is_(None),
            )
        )
    )

    def _is_intangible(acc_no: str) -> bool:
        return acc_no.startswith("10")

    t_open = Decimal("0")
    t_add = Decimal("0")
    t_disp = Decimal("0")
    t_dep_year = Decimal("0")
    t_dep_acc = Decimal("0")
    i_open = Decimal("0")
    i_add = Decimal("0")
    i_disp = Decimal("0")
    i_dep_year = Decimal("0")
    i_dep_acc = Decimal("0")

    disposed_asset_ids: set[int] = {
        a.id for a in assets if a.disposed_on is not None and a.disposed_on.year <= year
    }
    linear_assets = [
        a for a in assets if a.accounting_depreciation_method == ACCOUNTING_METHOD_LINEAR_MONTHLY
    ]
    linear_asset_ids = {a.id for a in linear_assets}
    assets_by_id = {a.id: a for a in assets}

    # 1. Monthly straight-line accounting-method assets follow their own cost basis
    #    and FixedAssetAccountingEvent history independently of tax saldo.
    for asset in linear_assets:
        intangible = _is_intangible(asset.account_number)
        brought = asset.opening_year is not None and asset.opening_value is not None
        if brought:
            assert asset.opening_year is not None  # noqa: S101
            assert asset.opening_value is not None  # noqa: S101
            if asset.opening_year > year:
                continue
            basis = asset.opening_value
            if asset.disposed_on is None or asset.disposed_on.year >= year:
                if intangible:
                    i_open += basis
                else:
                    t_open += basis
            if asset.disposed_on is not None and asset.disposed_on.year == year:
                if intangible:
                    i_disp += basis
                else:
                    t_disp += basis
        else:
            cost = asset.cost - (asset.grant if asset.grant_reduces_cost else Decimal("0"))
            if asset.acquired_on.year < year:
                if asset.disposed_on is None or asset.disposed_on.year >= year:
                    if intangible:
                        i_open += cost
                    else:
                        t_open += cost
            elif asset.acquired_on.year == year:
                if intangible:
                    i_add += cost
                else:
                    t_add += cost
            if asset.disposed_on is not None and asset.disposed_on.year == year:
                if intangible:
                    i_disp += cost
                else:
                    t_disp += cost

    # 2. Saldo-method assets and collective openings derive from anlegg_saldo.roll_forward
    #    so prior-year collective disposals, FixedAssetOpening disposals, and negativ_saldo
    #    income always agree with the closing balance sheet to the exact krone.
    #    Full tax depreciation is used ONLY to reconstruct gross opening cost from
    #    ``saldo_year.opening``; Note 4 depreciation excludes the ``linear_monthly``
    #    share that ``avskrivning._lines`` omits from the GL (tracked in step 3).
    rolled = await anlegg_saldo.roll_forward(db, company, year)
    reg_start = (
        rolled.register.start_year
        if rolled is not None
        else await anlegg_saldo.start_year(db, company)
    )
    linear_individual_keys = {
        anlegg_saldo.saldo_key(a)
        for a in linear_assets
        if Saldogruppe(a.saldogruppe) not in COLLECTIVE | PER_BUILDING
    }
    prior_tax_dep_by_key: dict[str, Decimal] = {}
    prior_gl_dep_by_key: dict[str, Decimal] = {}
    year_gl_dep_by_key: dict[str, Decimal] = {}
    for dep in depreciations:
        tax_signed = dep.amount if dep.kind == anlegg_saldo.DEPRECIATION else -dep.amount
        gl_signed = _gl_depreciation_for_row(
            dep,
            assets=assets,
            openings=openings,
            linear_asset_ids=linear_asset_ids,
            linear_individual_keys=linear_individual_keys,
            start_year=reg_start,
        )
        if dep.year < year:
            prior_tax_dep_by_key[dep.saldo_key] = (
                prior_tax_dep_by_key.get(dep.saldo_key, Decimal("0")) + tax_signed
            )
            prior_gl_dep_by_key[dep.saldo_key] = (
                prior_gl_dep_by_key.get(dep.saldo_key, Decimal("0")) + gl_signed
            )
        elif dep.year == year:
            year_gl_dep_by_key[dep.saldo_key] = (
                year_gl_dep_by_key.get(dep.saldo_key, Decimal("0")) + gl_signed
            )

    if rolled is not None:
        # When collective Saldogruppe B (goodwill) went negative and settled to GTK
        # in a prior year, saldo.py resets its opening to 0 while leaving the group
        # open for future acquisitions. Drop pre-settlement tax depreciation so
        # settled goodwill does not reappear as phantom cost/accumulated depreciation.
        if Saldogruppe.B.value in prior_tax_dep_by_key:
            last_b_settlement_year: int | None = None
            for prev_y in range(rolled.register.start_year, year):
                prev_rolled = await anlegg_saldo.roll_forward(db, company, prev_y)
                if prev_rolled is None:
                    continue
                if any(
                    sy.saldogruppe is Saldogruppe.B and sy.basis < Decimal("0")
                    for sy in prev_rolled.saldi
                ):
                    last_b_settlement_year = prev_y
            if last_b_settlement_year is not None:
                prior_tax_dep_by_key[Saldogruppe.B.value] = sum(
                    (
                        (dep.amount if dep.kind == anlegg_saldo.DEPRECIATION else -dep.amount)
                        for dep in depreciations
                        if dep.saldo_key == Saldogruppe.B.value
                        and last_b_settlement_year < dep.year < year
                    ),
                    Decimal("0"),
                )
                prior_gl_dep_by_key[Saldogruppe.B.value] = sum(
                    (
                        _gl_depreciation_for_row(
                            dep,
                            assets=assets,
                            openings=openings,
                            linear_asset_ids=linear_asset_ids,
                            linear_individual_keys=linear_individual_keys,
                            start_year=reg_start,
                        )
                        for dep in depreciations
                        if dep.saldo_key == Saldogruppe.B.value
                        and last_b_settlement_year < dep.year < year
                    ),
                    Decimal("0"),
                )

        rolled_start_year = rolled.register.start_year
        for saldo_year in rolled.saldi:
            if (
                saldo_year.saldogruppe not in COLLECTIVE | PER_BUILDING
                and saldo_year.asset_id in linear_asset_ids
            ):
                continue
            asset_obj = (
                assets_by_id.get(saldo_year.asset_id) if saldo_year.asset_id is not None else None
            )
            if asset_obj is not None:
                intangible = _is_intangible(asset_obj.account_number)
            elif saldo_year.accounts:
                intangible = _is_intangible(saldo_year.accounts[0].account_number)
            else:
                intangible = saldo_year.saldogruppe is Saldogruppe.B

            prior_tax_dep = prior_tax_dep_by_key.get(saldo_year.key, Decimal("0"))
            prior_gl_dep = prior_gl_dep_by_key.get(saldo_year.key, Decimal("0"))
            year_gl_dep = year_gl_dep_by_key.get(saldo_year.key, Decimal("0"))
            s_open_cost = saldo_year.opening + prior_tax_dep
            s_add = saldo_year.additions - saldo_year.grants
            s_disp_subtract = Decimal("0")

            # Subtract any linear_monthly asset that shares a collective tax saldo key
            # (cost/opening, current-year disposal proceeds, and prior-year disposal
            # residual) so its figures are not counted twice alongside step 1.
            if saldo_year.saldogruppe in COLLECTIVE | PER_BUILDING:
                for la in linear_assets:
                    if anlegg_saldo.saldo_key(la) != saldo_year.key:
                        continue
                    if la.opening_year is not None and la.opening_year > year:
                        continue
                    brought = la.opening_year is not None and la.opening_value is not None
                    if brought:
                        assert la.opening_year is not None  # noqa: S101
                        assert la.opening_value is not None  # noqa: S101
                        if rolled_start_year <= la.opening_year <= year:
                            s_open_cost -= la.opening_value
                    else:
                        la_cost = la.cost - (la.grant if la.grant_reduces_cost else Decimal("0"))
                        if la.acquired_on.year == year:
                            if year >= rolled_start_year:
                                s_add -= la_cost
                        elif rolled_start_year <= la.acquired_on.year < year:
                            s_open_cost -= la_cost
                    if la.disposed_on is not None:
                        if la.disposed_on.year == year:
                            s_disp_subtract += anlegg_saldo.proceeds_for_tax(la)
                        elif rolled_start_year <= la.disposed_on.year < year:
                            s_open_cost += anlegg_saldo.proceeds_for_tax(la)

            is_leaving_individual = (
                saldo_year.disposed_on is not None
                and saldo_year.saldogruppe not in SALE_REDUCES_SALDO
            )
            settled_goodwill = (
                saldo_year.saldogruppe is Saldogruppe.B and saldo_year.basis < Decimal("0")
            )
            if is_leaving_individual or settled_goodwill:
                s_disp = max(Decimal("0"), s_open_cost + s_add)
                s_acc_dep = Decimal("0")
            else:
                s_disp = max(Decimal("0"), saldo_year.disposals - s_disp_subtract)
                s_acc_dep = prior_gl_dep + year_gl_dep

            if intangible:
                i_open += s_open_cost
                i_add += s_add
                i_disp += s_disp
                i_dep_year += year_gl_dep
                i_dep_acc += s_acc_dep
            else:
                t_open += s_open_cost
                t_add += s_add
                t_disp += s_disp
                t_dep_year += year_gl_dep
                t_dep_acc += s_acc_dep
    else:
        # Fallback for years before 2024 where tax saldo rules are not defined.
        disposed_individual_keys = {
            anlegg_saldo.saldo_key(a)
            for a in assets
            if a.id in disposed_asset_ids and Saldogruppe(a.saldogruppe) not in SALE_REDUCES_SALDO
        }
        for op in openings:
            if op.account_number is None:
                continue
            if _is_intangible(op.account_number):
                i_open += op.amount
            else:
                t_open += op.amount
        for asset in assets:
            if asset.id in linear_asset_ids:
                continue
            intangible = _is_intangible(asset.account_number)
            group = Saldogruppe(asset.saldogruppe)
            if reg_start is not None and asset.acquired_on.year < reg_start:
                continue
            cost = asset.cost - (asset.grant if asset.grant_reduces_cost else Decimal("0"))
            if asset.acquired_on.year < year:
                if asset.disposed_on is None or asset.disposed_on.year >= year:
                    if intangible:
                        i_open += cost
                    else:
                        t_open += cost
            elif asset.acquired_on.year == year:
                if intangible:
                    i_add += cost
                else:
                    t_add += cost
            if asset.disposed_on is not None and asset.disposed_on.year == year:
                disp = anlegg_saldo.proceeds_for_tax(asset) if group in SALE_REDUCES_SALDO else cost
                if intangible:
                    i_disp += disp
                else:
                    t_disp += disp
        for dep in depreciations:
            signed = _gl_depreciation_for_row(
                dep,
                assets=assets,
                openings=openings,
                linear_asset_ids=linear_asset_ids,
                linear_individual_keys=linear_individual_keys,
                start_year=reg_start,
            )
            intangible = _is_intangible(dep.account_number)
            if dep.year == year:
                if intangible:
                    i_dep_year += signed
                else:
                    t_dep_year += signed
            if dep.saldo_key in disposed_individual_keys:
                continue
            if intangible:
                i_dep_acc += signed
            else:
                t_dep_acc += signed

    # 3. Posted accounting events (linear_monthly depreciation and regnskapsloven § 5-3
    #    impairment write-downs on either method).
    for ev in accounting_events:
        intangible = _is_intangible(ev.asset_account_number)
        if ev.period_year == year:
            if intangible:
                i_dep_year += ev.amount
            else:
                t_dep_year += ev.amount
        if ev.asset_id in disposed_asset_ids:
            continue
        if intangible:
            i_dep_acc += ev.amount
        else:
            t_dep_acc += ev.amount

    t_close_raw = t_open + t_add - t_disp
    i_close_raw = i_open + i_add - i_disp
    t_close = max(Decimal("0"), t_close_raw)
    i_close = max(Decimal("0"), i_close_raw)
    return FixedAssetNoteSummary(
        tangible_opening_cost=round_kr(t_open),
        tangible_additions=round_kr(t_add),
        tangible_disposals=round_kr(t_disp),
        tangible_closing_cost=round_kr(t_close),
        tangible_year_depreciation=round_kr(t_dep_year),
        tangible_accumulated_depreciation=round_kr(t_dep_acc),
        tangible_carrying_value=max(0, round_kr(t_close_raw - t_dep_acc)),
        intangible_opening_cost=round_kr(i_open),
        intangible_additions=round_kr(i_add),
        intangible_disposals=round_kr(i_disp),
        intangible_closing_cost=round_kr(i_close),
        intangible_year_depreciation=round_kr(i_dep_year),
        intangible_accumulated_depreciation=round_kr(i_dep_acc),
        intangible_carrying_value=max(0, round_kr(i_close_raw - i_dep_acc)),
    )


def _board_members_from_snapshot(unit: dict[str, Any] | None) -> tuple[dict[str, Any], ...]:
    """Extract board / daglig leder defaults from the stored Enhetsregisteret snapshot."""
    if not isinstance(unit, dict):
        return ()
    roles = unit.get("roles")
    if not isinstance(roles, list):
        return ()
    members: list[dict[str, Any]] = []
    for entry in roles:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        role = str(entry.get("role") or entry.get("description") or "").strip()
        if name:
            members.append({"name": name, "role": role or "Styremedlem"})
    return tuple(members[:20])


def _register_year(raw: object) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw if 1900 <= raw <= 2100 else None
    if isinstance(raw, str):
        text = raw.strip()
        if len(text) >= 4 and text[:4].isascii() and text[:4].isdigit():
            parsed = int(text[:4])
            return parsed if 1900 <= parsed <= 2100 else None
    return None
