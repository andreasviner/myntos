"""The anleggsregister itself: adding, changing and disposing of assets, and the opening saldi.

**What is checked, and why here.** The register is what the saldo is rolled
forward from (:mod:`.saldo`), so an asset that cannot be placed in a saldo is
refused when it is entered rather than found missing in December:

- the account is an asset account in the company's kontoplan (10xx to 12xx,
  NS 4102's anleggsmidler), because the depreciation voucher credits it;
- a grant is no larger than the cost it is a grant towards;
- a raised rate (husdyrbygg, kort levetid, frukt- and bærfelt) belongs to
  group h only, which is where § 14-43 annet and tredje ledd put them;
- a group j installation hangs off a building (an h or i asset) of the same
  company, or off no building at all;
- an asset in a group with a saldo per asset (e to i), a time-limited right or
  a non-depreciable asset, delivered before the register's first year, brings
  its tax value at the start of that year (``opening_value``). Its cost is
  history the old program depreciated, and without the value it would be
  missing from every saldo. An asset in a collective group (a to d) or in j
  never does: it is already inside its group's opening saldo
  (:class:`~myntos.domain.anlegg.models.FixedAssetOpening`), and a value of its
  own would count it twice.

**A closed year is frozen.** Any change that would alter a saldo in a closed
year (the year an asset entered, the year it left, the year its opening value
belongs to) is refused with :class:`RegisterYearClosedError`. That year's
skattemelding was built from the saldo as it stood; the register behind it
must keep saying the same thing, as the ledger behind a closed year does.

**The purchase voucher fills in what it can.** An asset may name the voucher
it was bought on (``transaction_pk``), looked up through the company so a
sibling company's voucher is simply not found. When the account, the cost or
the date is left out, they are read off that voucher's one debit on an asset
account: the person registered the purchase once already, and typing it again
is how the two come to disagree.
"""

from __future__ import annotations

import re
from collections.abc import Set as AbstractSet
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import saldo
from myntos.domain.anlegg._openings import (
    OPENING_GROUPS as OPENING_GROUPS,
)
from myntos.domain.anlegg._openings import (
    OpeningInput as OpeningInput,
)
from myntos.domain.anlegg._openings import (
    list_openings as list_openings,
)
from myntos.domain.anlegg._openings import (
    set_openings as set_openings,
)
from myntos.domain.anlegg.errors import (
    FixedAssetNotFoundError,
    InvalidFixedAssetError,
    RegisterYearClosedError,
)
from myntos.domain.anlegg.errors import InvalidOpeningSaldoError as InvalidOpeningSaldoError
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetAccountingEvent,
    FixedAssetOpening,
)
from myntos.domain.anlegg.rules import (
    ACCOUNTING_METHOD_LINEAR_MONTHLY,
    ACCOUNTING_METHOD_SALDO,
    ACCOUNTING_METHODS,
    BUILDING_GROUPS,
    COLLECTIVE,
    PER_BUILDING,
    ZERO,
    Saldogruppe,
    Satsvariant,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError, VoucherNotFoundError
from myntos.domain.ledger.models import Account, AccountType, Company, FinancialYear

_CENT = Decimal("0.01")
_MAX_ANLEGG_AMOUNT = Decimal("999999999999.99")
_MAX_PG_INT32 = 2_147_483_647
_CTRL_SINGLE_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_MULTI_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _is_valid_pg_int32(value: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _reject_control_chars(
    value: str | None,
    *,
    multiline: bool = False,
    error: type[Exception] = InvalidFixedAssetError,
) -> None:
    if value is None:
        return
    pattern = _CTRL_MULTI_RE if multiline else _CTRL_SINGLE_RE
    if pattern.search(value):
        raise error("feltet inneholder ugyldige tegn")


async def _lock_open_company(db: AsyncSession, company: Company) -> Company:
    """Lock ``Company`` ``FOR UPDATE`` and refuse concurrently soft-deleted books."""
    locked = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return locked


#: NS 4102's anleggsmidler: immaterielle (10), tomter og bygninger (11),
#: transportmidler, maskiner og inventar (12). Class 13 is financial assets,
#: which are not driftsmidler and are not depreciated.
ASSET_ACCOUNT_PREFIXES = ("10", "11", "12")


@dataclass(frozen=True)
class AssetInput:
    """An asset as a person or an agent describes it. None means "not given"."""

    description: str
    saldogruppe: str
    account_number: str | None = None
    acquired_on: date | None = None
    cost: Decimal | None = None
    grant: Decimal = ZERO
    grant_reduces_cost: bool = True
    rate_variant: str | None = None
    transaction_pk: int | None = None
    building_id: int | None = None
    opening_value: Decimal | None = None
    useful_life_years: int | None = None
    accounting_depreciation_method: str = ACCOUNTING_METHOD_SALDO
    useful_life_months: int | None = None
    residual_value: Decimal = ZERO
    depreciation_start_date: date | None = None
    note: str | None = None


@dataclass(frozen=True)
class AssetPatchInput:
    """Partial fields for PATCHing an asset under ``FOR UPDATE`` using ``fields_set``."""

    description: str | None = None
    saldogruppe: str | None = None
    account_number: str | None = None
    acquired_on: date | None = None
    cost: Decimal | None = None
    grant: Decimal | None = None
    grant_reduces_cost: bool | None = None
    rate_variant: str | None = None
    transaction_pk: int | None = None
    building_id: int | None = None
    opening_value: Decimal | None = None
    useful_life_years: int | None = None
    accounting_depreciation_method: str | None = None
    useful_life_months: int | None = None
    residual_value: Decimal | None = None
    depreciation_start_date: date | None = None
    note: str | None = None


_ASSET_PATCH_ALIASES: dict[str, str] = {"voucher_id": "transaction_pk"}
_ASSET_PATCH_FIELDS: tuple[str, ...] = (
    "description",
    "saldogruppe",
    "account_number",
    "acquired_on",
    "cost",
    "grant",
    "grant_reduces_cost",
    "rate_variant",
    "transaction_pk",
    "building_id",
    "opening_value",
    "useful_life_years",
    "accounting_depreciation_method",
    "useful_life_months",
    "residual_value",
    "depreciation_start_date",
    "note",
)


def _merge_asset_patch(
    asset: FixedAsset, patch: AssetPatchInput, fields_set: AbstractSet[str]
) -> AssetInput:
    """Merge a partial PATCH onto the locked ``asset`` snapshot."""
    sent = {_ASSET_PATCH_ALIASES.get(name, name) for name in fields_set}
    merged = asdict(as_input(asset))
    for field_name in _ASSET_PATCH_FIELDS:
        if field_name not in sent:
            continue
        value = getattr(patch, field_name)
        if value is None and field_name in {"description", "saldogruppe"}:
            continue  # required: null leaves them as they are
        merged[field_name] = value
    if merged.get("grant") is None:
        merged["grant"] = ZERO
    if merged.get("grant_reduces_cost") is None:
        merged["grant_reduces_cost"] = True
    if merged.get("accounting_depreciation_method") is None:
        merged["accounting_depreciation_method"] = ACCOUNTING_METHOD_SALDO
    if merged.get("residual_value") is None:
        merged["residual_value"] = ZERO
    return AssetInput(**merged)


def as_input(asset: FixedAsset) -> AssetInput:
    """The stored asset as an input, so a partial change can be merged onto it."""
    return AssetInput(
        description=asset.description,
        saldogruppe=asset.saldogruppe,
        account_number=asset.account_number,
        acquired_on=asset.acquired_on,
        cost=asset.cost,
        grant=asset.grant,
        grant_reduces_cost=asset.grant_reduces_cost,
        rate_variant=asset.rate_variant,
        transaction_pk=asset.transaction_pk,
        building_id=asset.building_id,
        opening_value=asset.opening_value,
        useful_life_years=asset.useful_life_years,
        accounting_depreciation_method=asset.accounting_depreciation_method,
        useful_life_months=asset.useful_life_months,
        residual_value=asset.residual_value,
        depreciation_start_date=asset.depreciation_start_date,
        note=asset.note,
    )


# --- Reading ----------------------------------------------------------------------------


async def get_asset(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> FixedAsset:
    """One asset of ``company``'s. Another company's is the same 404 as one that never was."""
    if not _is_valid_pg_int32(asset_id):
        raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")
    query = select(FixedAsset).where(FixedAsset.id == asset_id, FixedAsset.company_id == company.id)
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    elif populate_existing:
        query = query.execution_options(populate_existing=True)
    asset = await db.scalar(query)
    if asset is None:
        raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")
    return asset


async def list_assets(
    db: AsyncSession, *, company: Company, populate_existing: bool = False
) -> list[FixedAsset]:
    query = (
        select(FixedAsset)
        .where(FixedAsset.company_id == company.id)
        .order_by(FixedAsset.acquired_on, FixedAsset.id)
    )
    if populate_existing:
        query = query.execution_options(populate_existing=True)
    return list(await db.scalars(query))


# --- Shared checks ------------------------------------------------------------------------


def _money(
    value: Decimal,
    what: str,
    *,
    signed: bool = False,
    error: type[Exception] = InvalidFixedAssetError,
) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise error(f"{what} må være et gyldig beløp")
    if abs(value) > _MAX_ANLEGG_AMOUNT:
        raise error(f"{what} er for stort")
    try:
        quantized = value.quantize(_CENT)
    except InvalidOperation:
        raise error(f"{what} er for stort") from None
    if value != quantized:
        raise error(f"{what} har brøkdeler av et øre")
    if not signed and quantized < ZERO:
        raise error(f"{what} kan ikke være negativ")
    return quantized


async def _closed_years(
    db: AsyncSession, company: Company, *, lock_years: set[int] | None = None
) -> set[int]:
    if lock_years:
        await db.execute(
            select(FinancialYear.id)
            .where(
                FinancialYear.company_id == company.id,
                FinancialYear.year.in_(sorted(lock_years)),
            )
            .order_by(FinancialYear.id.asc())
            .with_for_update(read=True)
        )
    return {
        int(year)
        for year in await db.scalars(
            select(FinancialYear.year).where(
                FinancialYear.company_id == company.id, FinancialYear.closed_at.is_not(None)
            )
        )
    }


def _touched_years(asset: AssetInput | FixedAsset, start: int | None) -> set[int]:
    """The years whose saldo this asset changes: entering, its opening value, and leaving."""
    years: set[int] = set()
    if asset.acquired_on is not None and (start is None or asset.acquired_on.year >= start):
        years.add(asset.acquired_on.year)
    if isinstance(asset, FixedAsset):
        if asset.opening_year is not None:
            years.add(asset.opening_year)
        if asset.disposed_on is not None:
            years.add(asset.disposed_on.year)
    return years


def _refuse_closed(touched: set[int], closed: set[int]) -> None:
    hit = sorted(touched & closed)
    if hit:
        years = ", ".join(str(y) for y in hit)
        raise RegisterYearClosedError(
            f"endringen ville endret saldoen for {years}, som er avsluttet. Skattemeldingen for "
            "et avsluttet år er levert på saldoen slik den sto; gjenåpne året under "
            "Årsavslutning hvis registeret må rettes"
        )


async def _asset_account(
    db: AsyncSession, company: Company, number: str, error: type[Exception]
) -> Account:
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == number)
    )
    if account is None:
        raise error(f"konto {number} finnes ikke i kontoplanen")
    if account.account_type is not AccountType.EIENDEL or not number.startswith(
        ASSET_ACCOUNT_PREFIXES
    ):
        raise error(
            f"konto {number} er ikke en konto for anleggsmidler. Driftsmidler står på "
            "kontoene 1000 til 1299 i kontoplanen"
        )
    return account


async def _building(
    db: AsyncSession,
    company: Company,
    building_id: int,
    own_id: int | None,
    error: type[Exception],
    *,
    for_update: bool = True,
) -> FixedAsset:
    if not _is_valid_pg_int32(building_id):
        raise FixedAssetNotFoundError("finner ikke bygningen i anleggsregisteret")
    stmt = select(FixedAsset).where(
        FixedAsset.id == building_id, FixedAsset.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    building = await db.scalar(stmt)
    if building is None:
        raise FixedAssetNotFoundError("finner ikke bygningen i anleggsregisteret")
    if building.id == own_id or Saldogruppe(building.saldogruppe) not in BUILDING_GROUPS:
        raise error(
            "en fast teknisk installasjon hører til en bygning i saldogruppe h eller i "
            "(skatteloven § 14-41 første ledd j)"
        )
    return building


# --- Assets -------------------------------------------------------------------------------


async def _resolve(
    db: AsyncSession, company: Company, data: AssetInput, *, own_id: int | None
) -> tuple[AssetInput, int | None]:
    """Check ``data`` and fill in what the purchase voucher says. Raises on the first problem.

    Returns the checked input and the year its opening value belongs to, which
    nobody types: it is the register's first year.
    """
    _reject_control_chars(data.description)
    _reject_control_chars(data.saldogruppe)
    _reject_control_chars(data.account_number)
    _reject_control_chars(data.rate_variant)
    _reject_control_chars(data.accounting_depreciation_method)
    _reject_control_chars(data.note, multiline=True)
    description = data.description.strip()
    if not description:
        raise InvalidFixedAssetError("driftsmidlet må ha en beskrivelse")
    try:
        group = Saldogruppe(data.saldogruppe)
    except ValueError:
        raise InvalidFixedAssetError(f"ukjent saldogruppe {data.saldogruppe!r}") from None
    variant: str | None = None
    if data.rate_variant:
        try:
            variant = Satsvariant(data.rate_variant).value
        except ValueError:
            raise InvalidFixedAssetError(f"ukjent satsvariant {data.rate_variant!r}") from None
        if group is not Saldogruppe.H:
            raise InvalidFixedAssetError(
                "forhøyet sats (husdyrbygg, kort levetid, frukt- og bærfelt) gjelder bare "
                "saldogruppe h (skatteloven § 14-43 annet og tredje ledd)"
            )

    account_number = data.account_number.strip() if data.account_number else None
    cost = data.cost
    acquired_on = data.acquired_on
    if data.transaction_pk is not None:
        if not _is_valid_pg_int32(data.transaction_pk):
            raise VoucherNotFoundError("finner ikke bilaget")
        voucher = await ledger_service.get_voucher(
            db, company=company, voucher_pk=data.transaction_pk
        )
        debits: dict[str, Decimal] = {}
        for line in voucher.lines:
            number = line.account.account_number
            if number.startswith(ASSET_ACCOUNT_PREFIXES) and line.debit > ZERO:
                debits[number] = debits.get(number, ZERO) + line.debit
        if account_number is None:
            if len(debits) != 1:
                raise InvalidFixedAssetError(
                    f"bilag {voucher.transaction_id} har "
                    + ("ingen" if not debits else "flere")
                    + " debetposteringer på anleggskontoer; oppgi konto og kostpris"
                )
            account_number = next(iter(debits))
        if cost is None:
            cost = debits.get(account_number)
        if acquired_on is None:
            acquired_on = voucher.transaction_date
    if account_number is None:
        raise InvalidFixedAssetError("oppgi kontoen driftsmidlet står på")
    if acquired_on is None:
        raise InvalidFixedAssetError("oppgi datoen driftsmidlet ble levert")
    if cost is None or cost <= ZERO:
        raise InvalidFixedAssetError("oppgi kostprisen (inngangsverdien), større enn null")
    cost = _money(cost, "kostprisen")
    grant = _money(data.grant, "tilskuddet")
    if grant > cost:
        raise InvalidFixedAssetError("tilskuddet kan ikke være større enn kostprisen")
    await _asset_account(db, company, account_number, InvalidFixedAssetError)

    building_id = data.building_id
    if building_id is not None:
        if group is not Saldogruppe.J:
            raise InvalidFixedAssetError("bare saldogruppe j (tekniske installasjoner) har bygning")
        await _building(db, company, building_id, own_id, InvalidFixedAssetError)

    life = data.useful_life_years
    if group is Saldogruppe.LINEAER:
        if life is None or not 1 <= life <= 100:
            raise InvalidFixedAssetError(
                "en tidsbegrenset rettighet avskrives lineært over levetiden (skatteloven "
                "§ 14-50); oppgi hvor mange år den varer"
            )
    else:
        life = None

    start = await saldo.start_year(db, company)
    brought = start is not None and acquired_on.year < start
    opening_value = data.opening_value
    opening_year: int | None = None
    if group in COLLECTIVE | PER_BUILDING:
        if opening_value is not None:
            raise InvalidFixedAssetError(
                f"saldogruppe {group.value} avskrives under ett. Verdien ved registerets start "
                "føres som inngående saldo for gruppen, ikke per driftsmiddel"
            )
    elif brought:
        if opening_value is None:
            raise InvalidFixedAssetError(
                f"driftsmidlet ble levert før {start}, det første året anleggsregisteret dekker. "
                f"Oppgi skattemessig verdi (saldoverdi) ved inngangen til {start}"
            )
        opening_value = _money(opening_value, "inngående verdi")
        opening_year = start
    elif opening_value is not None:
        raise InvalidFixedAssetError(
            "inngående verdi gjelder bare driftsmidler levert før anleggsregisterets første år"
        )

    method = (data.accounting_depreciation_method or ACCOUNTING_METHOD_SALDO).strip()
    if method not in ACCOUNTING_METHODS:
        raise InvalidFixedAssetError(
            f"ukjent regnskapsmessig avskrivningsmetode {data.accounting_depreciation_method!r}; "
            "bruk 'saldo' eller 'linear_monthly'"
        )
    residual_value = _money(data.residual_value, "utrangeringsverdien")
    effective_basis = (
        opening_value
        if opening_value is not None
        else (cost - (grant if data.grant_reduces_cost else ZERO))
    )
    if residual_value > effective_basis:
        raise InvalidFixedAssetError(
            "utrangeringsverdien kan ikke være høyere enn avskrivningsgrunnlaget"
        )
    useful_life_months = data.useful_life_months
    if useful_life_months is not None and not 1 <= useful_life_months <= 1200:
        raise InvalidFixedAssetError("levetid i måneder må være mellom 1 og 1200")
    depreciation_start_date = data.depreciation_start_date
    if depreciation_start_date is not None and depreciation_start_date < acquired_on:
        raise InvalidFixedAssetError("startdato for avskrivning kan ikke være før leveringsdatoen")
    if method == ACCOUNTING_METHOD_LINEAR_MONTHLY:
        if group is Saldogruppe.IKKE_AVSKRIVBAR:
            raise InvalidFixedAssetError(
                "ikke-avskrivbare driftsmidler (som tomt eller melkekvote) kan ikke avskrives "
                "lineært månedlig"
            )
        if useful_life_months is None:
            raise InvalidFixedAssetError(
                "oppgi levetid i måneder (1 til 1200) for lineær månedlig "
                "regnskapsmessig avskrivning"
            )

    note = (data.note or "").strip()[:1000] or None
    resolved = AssetInput(
        description=description[:255],
        saldogruppe=group.value,
        account_number=account_number,
        acquired_on=acquired_on,
        cost=cost,
        grant=grant,
        grant_reduces_cost=data.grant_reduces_cost,
        rate_variant=variant,
        transaction_pk=data.transaction_pk,
        building_id=building_id,
        opening_value=opening_value,
        useful_life_years=life,
        accounting_depreciation_method=method,
        useful_life_months=useful_life_months,
        residual_value=residual_value,
        depreciation_start_date=depreciation_start_date,
        note=note,
    )
    return resolved, opening_year


def _apply(asset: FixedAsset, data: AssetInput, opening_year: int | None) -> None:
    asset.description = data.description
    asset.saldogruppe = data.saldogruppe
    asset.rate_variant = data.rate_variant
    asset.account_number = data.account_number or ""
    # _resolve refuses an asset without either, so this is for the type
    # checker; raised rather than asserted so it holds under ``python -O``.
    if data.acquired_on is None or data.cost is None:
        raise InvalidFixedAssetError("oppgi datoen driftsmidlet ble levert og kostprisen")
    asset.acquired_on = data.acquired_on
    asset.cost = data.cost
    asset.grant = data.grant
    asset.grant_reduces_cost = data.grant_reduces_cost
    asset.transaction_pk = data.transaction_pk
    asset.building_id = data.building_id
    asset.opening_value = data.opening_value
    asset.opening_year = opening_year
    asset.useful_life_years = data.useful_life_years
    asset.accounting_depreciation_method = data.accounting_depreciation_method
    asset.useful_life_months = data.useful_life_months
    asset.residual_value = data.residual_value
    asset.depreciation_start_date = data.depreciation_start_date
    asset.note = data.note


async def create_asset(
    db: AsyncSession, *, company: Company, data: AssetInput, created_by_user_id: int | None = None
) -> FixedAsset:
    # Canonical lock order: Company -> FixedAsset (ASC) -> FinancialYear.
    company = await _lock_open_company(db, company)
    resolved, opening_year = await _resolve(db, company, data, own_id=None)
    start = await saldo.start_year(db, company)
    touched = _touched_years(resolved, start)
    if opening_year is not None:
        touched.add(opening_year)
    _refuse_closed(touched, await _closed_years(db, company, lock_years=touched))
    asset = FixedAsset(company_id=company.id, created_by_user_id=created_by_user_id)
    _apply(asset, resolved, opening_year)
    db.add(asset)
    await db.flush()
    return asset


async def update_asset(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    data: AssetInput | None = None,
    patch: AssetPatchInput | None = None,
    fields_set: AbstractSet[str] | None = None,
) -> FixedAsset:
    """Replace or patch an asset under ``FOR UPDATE``, while every touched year is open."""
    if (data is None) == (patch is None):
        raise ValueError("pass either data or patch to update_asset")
    if not _is_valid_pg_int32(asset_id):
        raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")
    # Canonical lock order: Company -> FixedAsset (ASC) -> FinancialYear.
    company = await _lock_open_company(db, company)
    target_building_id: int | None = None
    if data is not None:
        target_building_id = data.building_id
    elif patch is not None and fields_set is not None and "building_id" in fields_set:
        target_building_id = patch.building_id
    if target_building_id is not None and target_building_id != asset_id:
        if not _is_valid_pg_int32(target_building_id):
            raise FixedAssetNotFoundError("finner ikke bygningen i anleggsregisteret")
        lock_ids = sorted({asset_id, target_building_id})
        await db.execute(
            select(FixedAsset.id)
            .where(FixedAsset.company_id == company.id, FixedAsset.id.in_(lock_ids))
            .order_by(FixedAsset.id.asc())
            .with_for_update()
        )
    asset = await get_asset(db, company=company, asset_id=asset_id, for_update=True)
    effective_data = (
        data
        if data is not None
        else _merge_asset_patch(
            asset,
            patch,  # type: ignore[arg-type]
            fields_set if fields_set is not None else frozenset(),
        )
    )
    resolved, opening_year = await _resolve(db, company, effective_data, own_id=asset.id)
    start = await saldo.start_year(db, company)
    touched = _touched_years(asset, start) | _touched_years(resolved, start)
    if opening_year is not None:
        touched.add(opening_year)
    _refuse_closed(touched, await _closed_years(db, company, lock_years=touched))
    if (
        asset.disposed_on is not None
        and resolved.acquired_on is not None
        and asset.disposed_on < resolved.acquired_on
    ):
        raise InvalidFixedAssetError("driftsmidlet kan ikke være levert etter at det gikk ut")
    if resolved.saldogruppe not in BUILDING_GROUPS and await _has_installations(db, asset):
        raise InvalidFixedAssetError(
            "bygningen har tekniske installasjoner (saldogruppe j) knyttet til seg, og må "
            "forbli i saldogruppe h eller i"
        )
    standing_accounting_events = list(
        await db.scalars(
            select(FixedAssetAccountingEvent).where(
                FixedAssetAccountingEvent.company_id == company.id,
                FixedAssetAccountingEvent.asset_id == asset.id,
                FixedAssetAccountingEvent.reversal_transaction_pk.is_(None),
            )
        )
    )
    if standing_accounting_events:
        if resolved.account_number != asset.account_number:
            raise InvalidFixedAssetError(
                "kan ikke endre balansekonto på et driftsmiddel som har bokførte "
                "regnskapsmessige avskrivninger eller nedskrivninger. Reverser hendelsene først"
            )
        if resolved.accounting_depreciation_method != asset.accounting_depreciation_method:
            raise InvalidFixedAssetError(
                "kan ikke endre regnskapsmessig avskrivningsmetode på et driftsmiddel som "
                "har bokførte regnskapsmessige avskrivninger eller nedskrivninger. "
                "Reverser hendelsene først"
            )
        posted_accounting_total = sum(
            (ev.amount for ev in standing_accounting_events), ZERO
        ).quantize(_CENT)
        new_cost = resolved.cost if resolved.cost is not None else asset.cost
        new_accounting_basis = (
            resolved.opening_value.quantize(_CENT)
            if resolved.opening_value is not None and opening_year is not None
            else max(
                new_cost - (resolved.grant if resolved.grant_reduces_cost else ZERO),
                ZERO,
            ).quantize(_CENT)
        )
        if new_cost < posted_accounting_total or new_accounting_basis < posted_accounting_total:
            raise InvalidFixedAssetError(
                "kostpris kan ikke settes lavere enn allerede bokførte regnskapsmessige "
                f"avskrivninger og nedskrivninger ({posted_accounting_total:.2f} kr)"
            )
        if resolved.acquired_on is not None and any(
            ev.event_date < resolved.acquired_on for ev in standing_accounting_events
        ):
            raise InvalidFixedAssetError(
                "leveringsdatoen kan ikke settes etter allerede bokførte regnskapsmessige "
                "avskrivninger eller nedskrivninger. Reverser hendelsene først"
            )
        effective_start = resolved.depreciation_start_date or resolved.acquired_on
        if effective_start is not None and any(
            ev.event_type == ACCOUNTING_METHOD_LINEAR_MONTHLY
            and (ev.period_year, ev.period_month) < (effective_start.year, effective_start.month)
            for ev in standing_accounting_events
        ):
            raise InvalidFixedAssetError(
                "startdato for avskrivning kan ikke settes etter allerede bokførte månedlige "
                "avskrivninger. Reverser hendelsene først"
            )
        linear_events = [
            ev
            for ev in standing_accounting_events
            if ev.event_type == ACCOUNTING_METHOD_LINEAR_MONTHLY
        ]
        if linear_events:
            posted_linear_total = sum((ev.amount for ev in linear_events), ZERO).quantize(_CENT)
            if new_accounting_basis - resolved.residual_value < posted_linear_total:
                raise InvalidFixedAssetError(
                    "utrangeringsverdien kan ikke settes så høyt at avskrivningsgrunnlaget blir "
                    f"lavere enn allerede bokførte månedlige avskrivninger "
                    f"({posted_linear_total:.2f} kr)"
                )
            if resolved.useful_life_months is not None and effective_start is not None:
                start_idx = effective_start.year * 12 + (effective_start.month - 1)
                end_idx = start_idx + resolved.useful_life_months
                if any(
                    ev.period_year * 12 + (ev.period_month - 1) >= end_idx for ev in linear_events
                ):
                    raise InvalidFixedAssetError(
                        "levetid i måneder kan ikke forkortes forbi allerede bokførte månedlige "
                        "avskrivninger. Reverser hendelsene først"
                    )
    _apply(asset, resolved, opening_year)
    await db.flush()
    return asset


async def _has_installations(db: AsyncSession, asset: FixedAsset) -> bool:
    return bool(
        await db.scalar(
            select(func.count())
            .select_from(FixedAsset)
            .where(
                FixedAsset.company_id == asset.company_id,
                FixedAsset.building_id == asset.id,
            )
        )
    ) or bool(
        await db.scalar(
            select(func.count())
            .select_from(FixedAssetOpening)
            .where(
                FixedAssetOpening.company_id == asset.company_id,
                FixedAssetOpening.building_id == asset.id,
            )
        )
    )


async def delete_asset(db: AsyncSession, *, company: Company, asset_id: int) -> None:
    """Take an asset out of the register, for one entered by mistake.

    Not how an asset leaves the business: that is a disposal
    (:func:`dispose`), which the saldo has to see. Refused for a building
    other rows hang off, and for an asset whose years include a closed one.
    """
    company = await _lock_open_company(db, company)
    asset = await get_asset(db, company=company, asset_id=asset_id, for_update=True)
    start = await saldo.start_year(db, company)
    touched = _touched_years(asset, start)
    _refuse_closed(touched, await _closed_years(db, company, lock_years=touched))
    if await _has_installations(db, asset):
        raise InvalidFixedAssetError(
            "bygningen har tekniske installasjoner eller en inngående saldo for saldogruppe j "
            "knyttet til seg. Fjern dem først"
        )
    has_events = bool(
        await db.scalar(
            select(func.count())
            .select_from(FixedAssetAccountingEvent)
            .where(
                FixedAssetAccountingEvent.company_id == company.id,
                FixedAssetAccountingEvent.asset_id == asset.id,
            )
        )
    )
    if has_events:
        raise InvalidFixedAssetError(
            "driftsmidlet har bokførte regnskapsmessige avskrivninger eller nedskrivninger og "
            "kan ikke slettes. Registrer avgang i stedet"
        )
    await db.delete(asset)
    await db.flush()


async def dispose(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    disposed_on: date,
    proceeds: Decimal,
) -> FixedAsset:
    """Record that the asset left: sold, taken out privately (uttak) or scrapped (``proceeds`` 0).

    Uttak is valued at market value (skatteloven § 5-2), so ``proceeds`` is
    then what the asset would have sold for. The money itself is posted where
    it came in (the register's «Salg av driftsmiddel»); this tells the saldo.
    """
    company = await _lock_open_company(db, company)
    asset = await get_asset(db, company=company, asset_id=asset_id, for_update=True)
    amount = _money(proceeds, "salgssummen")
    if disposed_on < asset.acquired_on:
        raise InvalidFixedAssetError("avgangen kan ikke være før driftsmidlet ble levert")
    start = await saldo.start_year(db, company)
    if start is not None and disposed_on.year < start:
        raise InvalidFixedAssetError(
            f"avgangen er før {start}, det første året anleggsregisteret dekker. Den er "
            "allerede med i saldoen som ble tatt med fra det gamle programmet"
        )
    standing_events = list(
        await db.scalars(
            select(FixedAssetAccountingEvent).where(
                FixedAssetAccountingEvent.company_id == company.id,
                FixedAssetAccountingEvent.asset_id == asset.id,
                FixedAssetAccountingEvent.reversal_transaction_pk.is_(None),
            )
        )
    )
    for ev in standing_events:
        if ev.event_type == ACCOUNTING_METHOD_LINEAR_MONTHLY:
            if (ev.period_year, ev.period_month) > (disposed_on.year, disposed_on.month):
                raise InvalidFixedAssetError(
                    "avgangsdatoen kan ikke være i en måned før allerede bokførte månedlige "
                    "avskrivninger. Reverser avskrivningene først"
                )
        elif ev.event_date > disposed_on:
            raise InvalidFixedAssetError(
                "avgangsdatoen kan ikke være før en bokført nedskrivning. "
                "Reverser nedskrivningen først"
            )
    touched = {disposed_on.year}
    if asset.disposed_on is not None:
        touched.add(asset.disposed_on.year)
    _refuse_closed(touched, await _closed_years(db, company, lock_years=touched))
    asset.disposed_on = disposed_on
    asset.disposal_proceeds = amount
    await db.flush()
    return asset


async def undo_disposal(db: AsyncSession, *, company: Company, asset_id: int) -> FixedAsset:
    """Take back a disposal recorded by mistake, while its year is open."""
    company = await _lock_open_company(db, company)
    asset = await get_asset(db, company=company, asset_id=asset_id, for_update=True)
    if asset.disposed_on is None:
        raise InvalidFixedAssetError("driftsmidlet har ingen registrert avgang")
    touched = {asset.disposed_on.year}
    _refuse_closed(touched, await _closed_years(db, company, lock_years=touched))
    asset.disposed_on = None
    asset.disposal_proceeds = None
    await db.flush()
    return asset
