"""Travel claim queries, view hydration, and ENK kjørebok annual km tracking."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger import posting
from myntos.domain.ledger.chart import REISE_JOURNAL_ID
from myntos.domain.ledger.lookups import (
    user_names_by_id as _user_names,
)
from myntos.domain.ledger.lookups import (
    voucher_numbers_by_id as _voucher_numbers,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.reise import rates as rate_rules
from myntos.domain.reise.errors import EnkKmCapExceededError, TravelClaimNotFoundError
from myntos.domain.reise.models import (
    ClaimStatus,
    ClaimType,
    ItemKind,
    TrackingSource,
    TravelClaim,
    TravelClaimItem,
)
from myntos.domain.reise.rates import (
    ENK_APPROACHING_KM_THRESHOLD,
    DiettType,
    RateScheme,
)

from ._common import (
    ClaimAttachmentView,
    ClaimItemView,
    ClaimView,
    KjorebokStatusView,
    VehicleKmStatus,
    _is_valid_pg_int32,
    is_enk,
)


def _claim_query() -> Select[tuple[TravelClaim]]:
    return select(TravelClaim).options(selectinload(TravelClaim.items))


async def get_claim_row(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> TravelClaim:
    """Load one claim scoped strictly to ``company.id`` or raise 404."""
    if not _is_valid_pg_int32(claim_id):
        raise TravelClaimNotFoundError("finner ikke reiseregningen eller kjøreboken")
    stmt = _claim_query().where(TravelClaim.id == claim_id, TravelClaim.company_id == company.id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    claim = await db.scalar(stmt)
    if claim is None:
        raise TravelClaimNotFoundError("finner ikke reiseregningen eller kjøreboken")
    return claim


async def _hydrate(
    db: AsyncSession, company: Company, claims: Sequence[TravelClaim]
) -> list[ClaimView]:
    if not claims:
        return []
    tx_pks: list[int | None] = []
    booked_pks: list[int] = []
    user_ids: list[int | None] = []
    for claim in claims:
        tx_pks.extend(
            (
                claim.transaction_pk,
                claim.payout_transaction_pk,
                claim.reversal_transaction_pk,
                claim.payout_reversal_transaction_pk,
            )
        )
        if claim.transaction_pk is not None:
            booked_pks.append(claim.transaction_pk)
        user_ids.extend((claim.approved_by_user_id, claim.created_by_user_id))

    voucher_map = await _voucher_numbers(db, company, tx_pks)
    user_map = await _user_names(db, user_ids)
    attachments_by_tx = await bilag_service.list_attachments(
        db, company=company, voucher_pks=booked_pks
    )

    views: list[ClaimView] = []
    for claim in claims:
        raw_attachments = (
            attachments_by_tx.get(claim.transaction_pk, [])
            if claim.transaction_pk is not None
            else []
        )
        views.append(
            ClaimView(
                id=claim.id,
                company_id=claim.company_id,
                claim_number=claim.claim_number,
                claim_type=ClaimType(claim.claim_type),
                status=ClaimStatus(claim.status),
                journal=REISE_JOURNAL_ID,
                employee_id=claim.employee_id,
                payroll_run_id=claim.payroll_run_id,
                claimant_name=claim.claimant_name,
                title=claim.title,
                purpose=claim.purpose,
                departure_at=claim.departure_at,
                return_at=claim.return_at,
                destination=claim.destination,
                rate_scheme=RateScheme(claim.rate_scheme),
                total_amount=claim.total_amount,
                tax_free_amount=claim.tax_free_amount,
                taxable_amount=claim.taxable_amount,
                transaction_id=claim.transaction_pk,
                voucher_no=(
                    voucher_map.get(claim.transaction_pk)
                    if claim.transaction_pk is not None
                    else None
                ),
                payout_transaction_id=claim.payout_transaction_pk,
                payout_voucher_no=(
                    voucher_map.get(claim.payout_transaction_pk)
                    if claim.payout_transaction_pk is not None
                    else None
                ),
                reversal_transaction_id=claim.reversal_transaction_pk,
                reversal_voucher_no=(
                    voucher_map.get(claim.reversal_transaction_pk)
                    if claim.reversal_transaction_pk is not None
                    else None
                ),
                payout_reversal_transaction_id=claim.payout_reversal_transaction_pk,
                payout_reversal_voucher_no=(
                    voucher_map.get(claim.payout_reversal_transaction_pk)
                    if claim.payout_reversal_transaction_pk is not None
                    else None
                ),
                approved_by_id=claim.approved_by_user_id,
                approved_by_name=(
                    user_map.get(claim.approved_by_user_id)
                    if claim.approved_by_user_id is not None
                    else None
                ),
                approved_at=claim.approved_at,
                created_by_id=claim.created_by_user_id,
                created_by_name=(
                    user_map.get(claim.created_by_user_id)
                    if claim.created_by_user_id is not None
                    else None
                ),
                created_at=claim.created_at,
                items=[
                    ClaimItemView(
                        id=item.id,
                        line_no=item.line_no,
                        item_kind=ItemKind(item.item_kind),
                        occurred_on=item.occurred_on,
                        description=item.description,
                        from_place=item.from_place,
                        to_place=item.to_place,
                        vehicle_reg=item.vehicle_reg,
                        km=item.km,
                        started_at=item.started_at,
                        ended_at=item.ended_at,
                        odometer_start=item.odometer_start,
                        odometer_end=item.odometer_end,
                        tracking_source=TrackingSource(item.tracking_source),
                        project_id=item.project_id,
                        passengers=item.passengers,
                        trailer=item.trailer,
                        off_road=item.off_road,
                        diett_type=DiettType(item.diett_type) if item.diett_type else None,
                        country_code=item.country_code,
                        quantity=item.quantity,
                        breakfast_covered=item.breakfast_covered,
                        lunch_covered=item.lunch_covered,
                        dinner_covered=item.dinner_covered,
                        gross_amount=item.gross_amount,
                        currency=item.currency,
                        foreign_amount=item.foreign_amount,
                        exchange_rate=item.exchange_rate,
                        tax_code=item.tax_code,
                        account_number=item.account_number,
                        tax_free_amount=item.tax_free_amount,
                        taxable_amount=item.taxable_amount,
                    )
                    for item in claim.items
                ],
                attachments=[
                    ClaimAttachmentView(
                        id=att.id,
                        filename=att.filename,
                        content_type=att.content_type,
                        byte_size=att.byte_size,
                    )
                    for att in raw_attachments
                ],
            )
        )
    return views


async def list_claims(
    db: AsyncSession,
    *,
    company: Company,
    claim_type: ClaimType | None = None,
    status_filter: ClaimStatus | None = None,
    year: int | None = None,
) -> list[ClaimView]:
    """List travel claims and kjørebok entries for ``company``, newest first."""
    query = _claim_query().where(TravelClaim.company_id == company.id)
    if claim_type is not None:
        query = query.where(TravelClaim.claim_type == claim_type.value)
    if status_filter is not None:
        query = query.where(TravelClaim.status == status_filter.value)
    rows = list(
        await db.scalars(query.order_by(TravelClaim.claim_number.desc(), TravelClaim.id.desc()))
    )
    if year is not None:
        rows = [
            claim
            for claim in rows
            if any(item.occurred_on.year == year for item in claim.items)
            or (not claim.items and claim.created_at.year == year)
        ]
    return await _hydrate(db, company, rows)


async def get_claim(
    db: AsyncSession,
    *,
    company: Company,
    claim_id: int,
    populate_existing: bool = False,
) -> ClaimView:
    """Return one hydrated travel claim or raise 404."""
    claim = await get_claim_row(
        db, company=company, claim_id=claim_id, populate_existing=populate_existing
    )
    return (await _hydrate(db, company, [claim]))[0]


async def hydrate_claims(
    db: AsyncSession, *, company: Company, claims: list[TravelClaim]
) -> list[ClaimView]:
    """Batch-hydrate a pre-filtered list of travel claims without N+1 queries."""
    return await _hydrate(db, company, claims)


# --- ENK kjørebok YTD tracking ---------------------------------------------------


async def _booked_enk_km_by_vehicle(
    db: AsyncSession, company: Company, year: int
) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    """Return ``(booked_km, booked_amount)`` per normalised vehicle key for ``year``."""
    rows = await db.execute(
        select(
            TravelClaimItem.vehicle_reg,
            func.coalesce(func.sum(TravelClaimItem.km), ZERO),
            func.coalesce(func.sum(TravelClaimItem.gross_amount), ZERO),
        )
        .join(TravelClaim, TravelClaim.id == TravelClaimItem.claim_id)
        .where(
            TravelClaim.company_id == company.id,
            TravelClaimItem.company_id == company.id,
            TravelClaim.claim_type == ClaimType.KJOREBOK.value,
            TravelClaim.status.in_((ClaimStatus.BOKFORT.value, ClaimStatus.UTBETALT.value)),
            TravelClaimItem.item_kind == ItemKind.KJORING.value,
            TravelClaimItem.occurred_on >= date(year, 1, 1),
            TravelClaimItem.occurred_on <= date(year, 12, 31),
        )
        .group_by(TravelClaimItem.vehicle_reg)
    )
    km_map: dict[str, Decimal] = {}
    amt_map: dict[str, Decimal] = {}
    for vehicle_reg, km_total, amt_total in rows:
        key = str(vehicle_reg) if vehicle_reg else ""
        km_map[key] = km_map.get(key, ZERO) + Decimal(str(km_total)).quantize(ORE)
        amt_map[key] = amt_map.get(key, ZERO) + Decimal(str(amt_total)).quantize(ORE)
    return km_map, amt_map


async def kjorebok_status(db: AsyncSession, *, company: Company, year: int) -> KjorebokStatusView:
    """Return ENK kjørebok YTD mileage per vehicle against the statutory < 6 000 km cap."""
    rates = rate_rules.rates_for_year(year)
    booked_km_map, booked_amt_map = await _booked_enk_km_by_vehicle(db, company, year)

    draft_rows = await db.execute(
        select(
            TravelClaimItem.vehicle_reg,
            func.coalesce(func.sum(TravelClaimItem.km), ZERO),
        )
        .join(TravelClaim, TravelClaim.id == TravelClaimItem.claim_id)
        .where(
            TravelClaim.company_id == company.id,
            TravelClaimItem.company_id == company.id,
            TravelClaim.claim_type == ClaimType.KJOREBOK.value,
            TravelClaim.status.in_((ClaimStatus.UTKAST.value, ClaimStatus.GODKJENT.value)),
            TravelClaimItem.item_kind == ItemKind.KJORING.value,
            TravelClaimItem.occurred_on >= date(year, 1, 1),
            TravelClaimItem.occurred_on <= date(year, 12, 31),
        )
        .group_by(TravelClaimItem.vehicle_reg)
    )
    draft_km_map: dict[str, Decimal] = {}
    for vehicle_reg, km_total in draft_rows:
        key = str(vehicle_reg) if vehicle_reg else ""
        draft_km_map[key] = draft_km_map.get(key, ZERO) + Decimal(str(km_total)).quantize(ORE)

    all_keys = sorted(set(booked_km_map) | set(draft_km_map))
    vehicles: list[VehicleKmStatus] = []
    for key in all_keys:
        booked_km = booked_km_map.get(key, ZERO)
        draft_km = draft_km_map.get(key, ZERO)
        booked_amt = booked_amt_map.get(key, ZERO)
        remaining = max(ZERO, rates.enk_km_cap - booked_km)
        percent_used = posting.quantize_money((booked_km / rates.enk_km_cap) * Decimal("100"))
        vehicles.append(
            VehicleKmStatus(
                vehicle_reg=key or None,
                booked_km=booked_km,
                draft_km=draft_km,
                booked_amount=booked_amt,
                cap_km=rates.enk_km_cap,
                remaining_km=remaining,
                percent_used=percent_used,
                approaching_cap=booked_km >= ENK_APPROACHING_KM_THRESHOLD,
                cap_reached=booked_km >= rates.enk_km_cap,
            )
        )

    return KjorebokStatusView(
        company_id=company.id,
        year=year,
        is_enk=is_enk(company),
        km_rate=rates.km_tax_free,
        cap_km=rates.enk_km_cap,
        total_booked_km=sum((v.booked_km for v in vehicles), start=ZERO),
        total_draft_km=sum((v.draft_km for v in vehicles), start=ZERO),
        total_booked_amount=sum((v.booked_amount for v in vehicles), start=ZERO),
        vehicles=vehicles,
    )


async def _enforce_enk_km_cap(db: AsyncSession, company: Company, claim: TravelClaim) -> None:
    """Refuse booking an ENK kjørebok if any vehicle would reach >= 6 000 km in a calendar year."""
    by_year_vehicle: dict[tuple[int, str], Decimal] = {}
    for item in claim.items:
        if item.item_kind != ItemKind.KJORING.value or item.km is None:
            continue
        key = (item.occurred_on.year, item.vehicle_reg or "")
        by_year_vehicle[key] = by_year_vehicle.get(key, ZERO) + item.km

    booked_by_year: dict[int, dict[str, Decimal]] = {}
    for (year, vehicle_key), batch_km in sorted(by_year_vehicle.items()):
        if year not in booked_by_year:
            booked_km_map, _ = await _booked_enk_km_by_vehicle(db, company, year)
            booked_by_year[year] = booked_km_map
        rates = rate_rules.rates_for_year(year)
        ytd_km = booked_by_year[year].get(vehicle_key, ZERO)
        projected = ytd_km + batch_km
        if projected >= rates.enk_km_cap:
            car_label = f"bil {vehicle_key}" if vehicle_key else "bilen"
            km_rate_str = f"{rates.km_tax_free:.2f}".replace(".", ",")
            cap_str = f"{int(rates.enk_km_cap):,}".replace(",", " ")
            raise EnkKmCapExceededError(
                f"ENK kjørebok kan bare føres etter standardsats ({km_rate_str} kr/km) inntil "
                f"{cap_str} km per år per bil. For {car_label} i {year} er det allerede bokført "
                f"{ytd_km:.2f} km, og denne kjøreboken legger til {batch_km:.2f} km "
                f"(samlet {projected:.2f} km). Ved {cap_str} km eller mer i næring regnes bilen "
                f"som yrkesbil, og faktiske bilkostnader skal føres på 7000-kontoer i stedet "
                f"for standardsats på konto 7080."
            )
