"""Per-næring / per-kommune fixed asset grouping and tax saldo summaries."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.anlegg.rules import COLLECTIVE, PER_BUILDING, Saldogruppe
from myntos.domain.ledger.models import Company
from myntos.domain.skatt_ekstra._common import ZERO, has_nul_byte, is_valid_pg_int32
from myntos.domain.skatt_ekstra.errors import (
    FixedAssetScopeNotFoundError,
    InvalidFixedAssetScopeError,
)
from myntos.domain.skatt_ekstra.models import FixedAssetScopeTag


@dataclass(frozen=True)
class AssetScopeTagView:
    asset_id: int
    description: str
    saldogruppe: str
    account_number: str
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None


@dataclass(frozen=True)
class ScopeSaldoBucket:
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None
    saldogruppe: str
    asset_count: int
    total_cost: Decimal
    total_grants: Decimal
    total_disposals: Decimal
    net_cost_basis: Decimal
    estimated_tax_closing: Decimal


@dataclass(frozen=True)
class AssetScopeSummary:
    year: int
    total_assets: int
    tagged_assets: int
    buckets: tuple[ScopeSaldoBucket, ...]


async def _require_asset(
    db: AsyncSession, company: Company, asset_id: int, *, for_update: bool = False
) -> FixedAsset:
    if not is_valid_pg_int32(asset_id):
        raise FixedAssetScopeNotFoundError("finner ikke driftsmiddelet")
    stmt = select(FixedAsset).where(
        FixedAsset.id == asset_id,
        FixedAsset.company_id == company.id,
    )
    if for_update:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    asset = await db.scalar(stmt)
    if asset is None:
        raise FixedAssetScopeNotFoundError("finner ikke driftsmiddelet")
    return asset


async def get_asset_scope_tag(
    db: AsyncSession, *, company: Company, asset_id: int
) -> AssetScopeTagView:
    """Fetch næring and kommune scope tag for one fixed asset owned by ``company``."""
    asset = await _require_asset(db, company, asset_id)
    tag = await db.scalar(
        select(FixedAssetScopeTag).where(
            FixedAssetScopeTag.company_id == company.id,
            FixedAssetScopeTag.asset_id == asset.id,
        )
    )
    return AssetScopeTagView(
        asset_id=asset.id,
        description=asset.description,
        saldogruppe=asset.saldogruppe,
        account_number=asset.account_number,
        naering_code=tag.naering_code if tag is not None else None,
        naering_name=tag.naering_name if tag is not None else None,
        kommune_number=tag.kommune_number if tag is not None else None,
        kommune_name=tag.kommune_name if tag is not None else None,
    )


async def upsert_asset_scope_tag(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    naering_code: str | None = None,
    naering_name: str | None = None,
    kommune_number: str | None = None,
    kommune_name: str | None = None,
) -> AssetScopeTagView:
    """Create or update the per-næring / per-kommune grouping tag for a fixed asset."""
    if any(has_nul_byte(v) for v in (naering_code, naering_name, kommune_number, kommune_name)):
        raise InvalidFixedAssetScopeError("feltet inneholder ugyldige tegn")
    asset = await _require_asset(db, company, asset_id, for_update=True)
    cleaned_kommune = kommune_number.strip() if kommune_number else None
    if cleaned_kommune is not None and (
        len(cleaned_kommune) != 4 or not cleaned_kommune.isascii() or not cleaned_kommune.isdigit()
    ):
        raise InvalidFixedAssetScopeError("kommunenummer må bestå av nøyaktig 4 sifre")

    cleaned_naering_code = (naering_code.strip()[:32] or None) if naering_code else None
    cleaned_naering_name = (naering_name.strip()[:120] or None) if naering_name else None
    cleaned_kommune_name = (kommune_name.strip()[:120] or None) if kommune_name else None

    tag_stmt = (
        select(FixedAssetScopeTag)
        .where(
            FixedAssetScopeTag.company_id == company.id,
            FixedAssetScopeTag.asset_id == asset.id,
        )
        .execution_options(populate_existing=True)
    )

    def _apply_tag(target: FixedAssetScopeTag) -> None:
        target.naering_code = cleaned_naering_code
        target.naering_name = cleaned_naering_name
        target.kommune_number = cleaned_kommune
        target.kommune_name = cleaned_kommune_name

    tag = await db.scalar(tag_stmt)
    if tag is None:
        new_tag = FixedAssetScopeTag(company_id=company.id, asset_id=asset.id)
        _apply_tag(new_tag)
        try:
            async with db.begin_nested():
                db.add(new_tag)
                await db.flush()
            tag = new_tag
        except IntegrityError:
            tag = await db.scalar(tag_stmt)
            if tag is None:
                raise
            _apply_tag(tag)
            await db.flush()
    else:
        _apply_tag(tag)
        await db.flush()

    return AssetScopeTagView(
        asset_id=asset.id,
        description=asset.description,
        saldogruppe=asset.saldogruppe,
        account_number=asset.account_number,
        naering_code=tag.naering_code,
        naering_name=tag.naering_name,
        kommune_number=tag.kommune_number,
        kommune_name=tag.kommune_name,
    )


async def summarize_assets_by_scope(
    db: AsyncSession, *, company: Company, year: int
) -> AssetScopeSummary:
    """Summarize fixed assets and tax saldo closing figures per næring, kommune, and saldogruppe."""
    assets = list(
        await db.scalars(
            select(FixedAsset)
            .where(FixedAsset.company_id == company.id)
            .order_by(FixedAsset.saldogruppe, FixedAsset.id)
        )
    )
    tags = list(
        await db.scalars(
            select(FixedAssetScopeTag).where(FixedAssetScopeTag.company_id == company.id)
        )
    )
    tag_by_asset = {t.asset_id: t for t in tags}

    # Pull tax closing values keyed by ``SaldoYear.key`` (e.g. ``"d"``, ``"h:10"``,
    # ``"j:10"``) so per-building ``Saldogruppe.J`` saldi (whose ``asset_id`` is
    # the building's id) never overwrite building ``h``/``i`` closing saldi.
    spec = await anlegg_saldo.specification(db, company=company, year=year)
    closing_by_key: dict[str, Decimal] = {}
    saldogruppe_by_key: dict[str, str] = {}
    for row in spec.saldi:
        closing_by_key[row.key] = closing_by_key.get(row.key, ZERO) + row.closing
        saldogruppe_by_key[row.key] = row.saldogruppe.value

    # Active assets up to and including ``year`` (excluding prior-year disposals)
    # indexed by ``saldo_key``, used to assign per-asset saldi directly and to
    # allocate collective / per-building ``j:<building_id>`` saldi proportionally.
    basis_by_key: dict[str, Decimal] = defaultdict(lambda: ZERO)
    weights_by_key: dict[str, dict[str, Decimal]] = defaultdict(dict)
    per_asset_by_key: dict[str, FixedAsset] = {}
    active_assets: list[FixedAsset] = []
    for asset in assets:
        if asset.acquired_on.year > year:
            continue
        if asset.disposed_on is not None and asset.disposed_on.year < year:
            continue
        active_assets.append(asset)
        skey = anlegg_saldo.saldo_key(asset)
        net_asset_basis = max(
            ZERO,
            asset.cost
            - anlegg_saldo.grant_deducted(asset)
            - (
                anlegg_saldo.proceeds_for_tax(asset)
                if asset.disposed_on is not None and asset.disposed_on.year <= year
                else ZERO
            ),
        )
        basis_by_key[skey] += net_asset_basis
        weights_by_key[skey][str(asset.id)] = net_asset_basis
        if Saldogruppe(asset.saldogruppe) not in COLLECTIVE | PER_BUILDING:
            per_asset_by_key[skey] = asset

    allocated_closing_by_asset_id: dict[int, Decimal] = {}
    opening_only_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for skey, closing_val in closing_by_key.items():
        grp = saldogruppe_by_key[skey]
        if Saldogruppe(grp) not in COLLECTIVE | PER_BUILDING:
            owner = per_asset_by_key.get(skey)
            if owner is not None:
                allocated_closing_by_asset_id[owner.id] = closing_val
            elif closing_val != ZERO:
                opening_only_by_group[grp] += closing_val
        elif basis_by_key[skey] > ZERO:
            for aid_str, share in anlegg_saldo.allocate(closing_val, weights_by_key[skey]).items():
                allocated_closing_by_asset_id[int(aid_str)] = share
        elif closing_val != ZERO:
            opening_only_by_group[grp] += closing_val

    grouped: dict[tuple[str | None, str | None, str | None, str | None, str], list[FixedAsset]] = (
        defaultdict(list)
    )
    tagged_count = 0

    for asset in active_assets:
        tag = tag_by_asset.get(asset.id)
        if tag is not None and (tag.naering_code or tag.kommune_number):
            tagged_count += 1
        key = (
            tag.naering_code if tag is not None else None,
            tag.naering_name if tag is not None else None,
            tag.kommune_number if tag is not None else None,
            tag.kommune_name if tag is not None else None,
            asset.saldogruppe,
        )
        grouped[key].append(asset)

    # Preserve opening-only collective / per-building saldi (from FixedAssetOpening)
    # even when no active FixedAsset rows carry positive basis for that saldo key.
    for grp, closing_val in opening_only_by_group.items():
        if closing_val != ZERO:
            grouped.setdefault((None, None, None, None, grp), [])

    buckets: list[ScopeSaldoBucket] = []
    for (ncode, nname, knum, kname, grp), grp_assets in sorted(
        grouped.items(),
        key=lambda item: (
            item[0][0] or "zzzz",
            item[0][1] or "",
            item[0][2] or "9999",
            item[0][3] or "",
            item[0][4],
        ),
    ):
        total_cost = sum((a.cost for a in grp_assets), start=ZERO)
        total_grants = sum((anlegg_saldo.grant_deducted(a) for a in grp_assets), start=ZERO)
        total_disposals = sum(
            (
                anlegg_saldo.proceeds_for_tax(a)
                if a.disposed_on is not None and a.disposed_on.year <= year
                else ZERO
                for a in grp_assets
            ),
            start=ZERO,
        )
        net_basis = (total_cost - total_grants - total_disposals).quantize(Decimal("0.01"))

        est_closing = sum(
            (allocated_closing_by_asset_id.get(a.id, ZERO) for a in grp_assets), start=ZERO
        )
        if (
            ncode is None
            and nname is None
            and knum is None
            and kname is None
            and grp in opening_only_by_group
        ):
            est_closing += opening_only_by_group[grp]

        buckets.append(
            ScopeSaldoBucket(
                naering_code=ncode,
                naering_name=nname,
                kommune_number=knum,
                kommune_name=kname,
                saldogruppe=grp,
                asset_count=len(grp_assets),
                total_cost=total_cost.quantize(Decimal("0.01")),
                total_grants=total_grants.quantize(Decimal("0.01")),
                total_disposals=total_disposals.quantize(Decimal("0.01")),
                net_cost_basis=net_basis,
                estimated_tax_closing=est_closing.quantize(Decimal("0.01")),
            )
        )

    return AssetScopeSummary(
        year=year,
        total_assets=len(active_assets),
        tagged_assets=tagged_count,
        buckets=tuple(buckets),
    )
