"""Opening saldi management for the fixed asset register (inngående saldoer).

Split out of :mod:`myntos.domain.anlegg.register` to keep each domain module
focused and under the modularity soft limit. Public symbols remain re-exported
from :mod:`myntos.domain.anlegg.register`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import saldo
from myntos.domain.anlegg.errors import (
    FixedAssetNotFoundError,
    InvalidOpeningSaldoError,
)
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetDepreciation,
    FixedAssetOpening,
)
from myntos.domain.anlegg.rules import (
    COLLECTIVE,
    PER_BUILDING,
    Saldogruppe,
    earliest_year,
    rules_for,
)
from myntos.domain.ledger.models import Company, FinancialYear, Transaction

#: The groups whose opening saldo is brought per group (or per building for j),
#: and the gevinst- og tapskonto.
OPENING_GROUPS = frozenset({g.value for g in COLLECTIVE | PER_BUILDING} | {saldo.GTK})


@dataclass(frozen=True)
class OpeningInput:
    """One opening saldo: a group (a to d, j, or ``gtk``), its account, and the signed amount."""

    saldogruppe: str
    amount: Decimal
    account_number: str | None = None
    building_id: int | None = None


async def list_openings(db: AsyncSession, *, company: Company) -> list[FixedAssetOpening]:
    return list(
        await db.scalars(
            select(FixedAssetOpening)
            .where(FixedAssetOpening.company_id == company.id)
            .order_by(FixedAssetOpening.saldogruppe, FixedAssetOpening.id)
        )
    )


async def set_openings(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    rows: Sequence[OpeningInput],
    created_by_user_id: int | None = None,
) -> list[FixedAssetOpening]:
    """Replace the opening saldi: the tax values the old program carried at the start of ``year``.

    ``year`` becomes the register's first year. The saldi are tax figures from
    last year's skattemelding (RF-1084/næringsspesifikasjonen's saldo
    specification, the column «utgående saldo»), not the balance on the
    account: the two part the first time anything was written down differently
    in the books. An empty list removes them.
    """
    from myntos.domain.anlegg.register import (
        _asset_account,
        _building,
        _closed_years,
        _is_valid_pg_int32,
        _lock_open_company,
        _money,
        _refuse_closed,
        _reject_control_chars,
        list_assets,
    )

    # Serialize concurrent set_openings and match canonical Company -> FixedAsset (ASC)
    # -> FinancialYear lock order so opening saldi cannot race assets or year close.
    company = await _lock_open_company(db, company)
    building_ids = sorted({row.building_id for row in rows if row.building_id is not None})
    if any(not _is_valid_pg_int32(bid) for bid in building_ids):
        raise FixedAssetNotFoundError("finner ikke bygningen i anleggsregisteret")
    if building_ids:
        await db.execute(
            select(FixedAsset.id)
            .where(FixedAsset.company_id == company.id, FixedAsset.id.in_(building_ids))
            .order_by(FixedAsset.id.asc())
            .with_for_update()
        )
    financial_year = await db.scalar(
        select(FinancialYear)
        .where(FinancialYear.company_id == company.id, FinancialYear.year == year)
        .execution_options(populate_existing=True)
    )
    if financial_year is None:
        raise InvalidOpeningSaldoError(f"selskapet har ikke noe regnskapsår {year} i Myntos")
    if rules_for(year) is None:
        raise InvalidOpeningSaldoError(
            "Myntos har satsene og beløpsgrensene fra inntektsåret 2024; inngående saldo kan "
            "ikke føres for et tidligere år"
        )
    existing = await list_openings(db, company=company)
    old_start = await saldo.start_year(db, company)
    first_fy = await db.scalar(
        select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
    )
    new_start = (
        year if rows else (max(int(first_fy), earliest_year()) if first_fy is not None else None)
    )
    touched_years = {year} | {row.year for row in existing}
    if old_start is not None and new_start is not None and old_start != new_start:
        lo, hi = min(old_start, new_start), max(old_start, new_start)
        for asset_row in await list_assets(db, company=company):
            for candidate in (
                asset_row.acquired_on.year,
                asset_row.opening_year,
                asset_row.disposed_on.year if asset_row.disposed_on is not None else None,
            ):
                if candidate is not None and lo <= candidate < hi:
                    touched_years.add(candidate)
    closed = await _closed_years(db, company, lock_years=touched_years)
    _refuse_closed(touched_years, closed)

    earlier = await db.scalar(
        select(func.min(FixedAssetDepreciation.year))
        .join(Transaction, Transaction.id == FixedAssetDepreciation.transaction_pk)
        .where(
            FixedAssetDepreciation.company_id == company.id,
            FixedAssetDepreciation.year < year,
            *saldo.standing_transaction_filter(),
        )
    )
    if earlier is not None:
        raise InvalidOpeningSaldoError(
            f"avskrivningene for {int(earlier)} er ført fra anleggsregisteret, så registeret "
            f"begynner før {year}. Reverser dem først hvis registeret skal begynne i {year}"
        )
    brought = await db.scalar(
        select(func.min(FixedAsset.opening_year)).where(
            FixedAsset.company_id == company.id,
            FixedAsset.opening_year.is_not(None),
            FixedAsset.opening_year != year,
        )
    )
    if brought is not None:
        raise InvalidOpeningSaldoError(
            f"driftsmidler i registeret har inngående verdi ved inngangen til {int(brought)}. "
            "Alle inngående verdier må gjelde samme år; rett dem først"
        )

    seen: set[tuple[str, int | None, str | None]] = set()
    created: list[FixedAssetOpening] = []
    for number, row in enumerate(rows, start=1):
        where = f"linje {number}"
        _reject_control_chars(row.saldogruppe, error=InvalidOpeningSaldoError)
        _reject_control_chars(row.account_number, error=InvalidOpeningSaldoError)
        if row.saldogruppe not in OPENING_GROUPS:
            raise InvalidOpeningSaldoError(
                f"{where}: inngående saldo føres for saldogruppe a, b, c, c2, d og j og for "
                "gevinst- og tapskontoen; driftsmidler i gruppe e til i får sin verdi hver for seg"
            )
        checked_amount = _money(
            row.amount,
            f"{where}: beløpet",
            signed=True,
            error=InvalidOpeningSaldoError,
        )
        account = row.account_number.strip() if row.account_number else None
        if row.saldogruppe == saldo.GTK:
            if account is not None or row.building_id is not None:
                raise InvalidOpeningSaldoError(
                    f"{where}: gevinst- og tapskontoen er en skattemessig saldo uten konto i "
                    "regnskapet"
                )
        else:
            if account is None:
                raise InvalidOpeningSaldoError(f"{where}: oppgi kontoen saldoen står på")
            await _asset_account(db, company, account, InvalidOpeningSaldoError)
        if row.building_id is not None:
            if row.saldogruppe != Saldogruppe.J.value:
                raise InvalidOpeningSaldoError(f"{where}: bare saldogruppe j hører til en bygning")
            await _building(db, company, row.building_id, None, InvalidOpeningSaldoError)
        key = (row.saldogruppe, row.building_id, account)
        if key in seen:
            raise InvalidOpeningSaldoError(f"{where}: samme saldo og konto står to ganger")
        seen.add(key)
        created.append(
            FixedAssetOpening(
                company_id=company.id,
                year=year,
                saldogruppe=row.saldogruppe,
                building_id=row.building_id,
                account_number=account,
                amount=checked_amount,
                created_by_user_id=created_by_user_id,
            )
        )
    for old in existing:
        await db.delete(old)
    await db.flush()
    db.add_all(created)
    await db.flush()
    return created
