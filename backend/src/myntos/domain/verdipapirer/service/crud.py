"""CRUD operations for owned securities and annual tax-wealth (formue) valuations.

Every query filters by ``company.id`` explicitly so another company's record
returns the same 404 as one that never existed (docs/company-isolation.md).
"""

from __future__ import annotations

from collections.abc import Set as AbstractSet

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.anlegg.errors import FixedAssetNotFoundError
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.ledger.models import Company
from myntos.domain.verdipapirer.errors import (
    FormueValuationNotFoundError,
    OwnedSecurityNotFoundError,
    SecurityStateError,
)
from myntos.domain.verdipapirer.models import FormueValuation, OwnedSecurity

from ._common import (
    FormueValuationInput,
    FormueValuationPatchInput,
    SecurityInput,
    SecurityPatchInput,
    _clean_security_input,
    _clean_valuation_input,
    _is_valid_pg_int32,
    _lock_open_company,
)

# --- OwnedSecurity CRUD -----------------------------------------------------------


async def list_securities(
    db: AsyncSession, *, company: Company, populate_existing: bool = False
) -> list[OwnedSecurity]:
    stmt = (
        select(OwnedSecurity)
        .where(OwnedSecurity.company_id == company.id)
        .options(selectinload(OwnedSecurity.transactions))
        .order_by(OwnedSecurity.name, OwnedSecurity.id)
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    return list(await db.scalars(stmt))


async def get_security(
    db: AsyncSession,
    *,
    company: Company,
    security_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> OwnedSecurity:
    if not _is_valid_pg_int32(security_id):
        raise OwnedSecurityNotFoundError("finner ikke verdipapiret i registeret")
    stmt = (
        select(OwnedSecurity)
        .where(OwnedSecurity.id == security_id, OwnedSecurity.company_id == company.id)
        .options(selectinload(OwnedSecurity.transactions))
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise OwnedSecurityNotFoundError("finner ikke verdipapiret i registeret")
    return row


async def create_security(
    db: AsyncSession,
    *,
    company: Company,
    data: SecurityInput,
    created_by_user_id: int | None = None,
) -> OwnedSecurity:
    company = await _lock_open_company(db, company)
    cleaned = _clean_security_input(data)
    row = OwnedSecurity(
        company_id=company.id,
        security_type=cleaned.security_type,
        name=cleaned.name,
        orgnr=cleaned.orgnr,
        isin=cleaned.isin,
        country_code=cleaned.country_code,
        quantity=cleaned.quantity,
        acquisition_cost=cleaned.acquisition_cost,
        account_code=cleaned.account_code,
        broker_account_number=cleaned.broker_account_number,
        book_value_adjustment=cleaned.book_value_adjustment,
        fritaksmetoden_eligible=cleaned.fritaksmetoden_eligible,
        acquired_on=cleaned.acquired_on,
        disposed_on=cleaned.disposed_on,
        realized_gain_loss=cleaned.realized_gain_loss,
        dividends_received=cleaned.dividends_received,
        note=cleaned.note,
        created_by_user_id=created_by_user_id,
    )
    db.add(row)
    await db.flush()
    return await get_security(db, company=company, security_id=row.id, populate_existing=True)


def _merge_security_patch(
    existing: OwnedSecurity, patch: SecurityPatchInput, fields_set: AbstractSet[str]
) -> SecurityInput:
    """Merge a partial PATCH onto the locked ``existing`` security row."""
    return SecurityInput(
        security_type=(
            patch.security_type
            if "security_type" in fields_set and patch.security_type is not None
            else existing.security_type
        ),
        name=(patch.name if "name" in fields_set and patch.name is not None else existing.name),
        orgnr=patch.orgnr if "orgnr" in fields_set else existing.orgnr,
        isin=patch.isin if "isin" in fields_set else existing.isin,
        country_code=(
            patch.country_code
            if "country_code" in fields_set and patch.country_code is not None
            else existing.country_code
        ),
        quantity=(
            patch.quantity
            if "quantity" in fields_set and patch.quantity is not None
            else existing.quantity
        ),
        acquisition_cost=(
            patch.acquisition_cost
            if "acquisition_cost" in fields_set and patch.acquisition_cost is not None
            else existing.acquisition_cost
        ),
        account_code=(
            patch.account_code
            if "account_code" in fields_set and patch.account_code is not None
            else existing.account_code
        ),
        broker_account_number=(
            patch.broker_account_number
            if "broker_account_number" in fields_set
            else existing.broker_account_number
        ),
        book_value_adjustment=(
            patch.book_value_adjustment
            if "book_value_adjustment" in fields_set and patch.book_value_adjustment is not None
            else existing.book_value_adjustment
        ),
        fritaksmetoden_eligible=(
            patch.fritaksmetoden_eligible
            if "fritaksmetoden_eligible" in fields_set and patch.fritaksmetoden_eligible is not None
            else existing.fritaksmetoden_eligible
        ),
        acquired_on=patch.acquired_on if "acquired_on" in fields_set else existing.acquired_on,
        disposed_on=patch.disposed_on if "disposed_on" in fields_set else existing.disposed_on,
        realized_gain_loss=(
            patch.realized_gain_loss
            if "realized_gain_loss" in fields_set and patch.realized_gain_loss is not None
            else existing.realized_gain_loss
        ),
        dividends_received=(
            patch.dividends_received
            if "dividends_received" in fields_set and patch.dividends_received is not None
            else existing.dividends_received
        ),
        note=patch.note if "note" in fields_set else existing.note,
    )


async def update_security(
    db: AsyncSession,
    *,
    company: Company,
    security_id: int,
    data: SecurityInput | None = None,
    patch: SecurityPatchInput | None = None,
    fields_set: AbstractSet[str] | None = None,
) -> OwnedSecurity:
    if (data is None) == (patch is None):
        raise ValueError("pass either data or patch to update_security")
    company = await _lock_open_company(db, company)
    row = await get_security(db, company=company, security_id=security_id, for_update=True)
    effective = (
        data
        if data is not None
        else _merge_security_patch(
            row,
            patch,  # type: ignore[arg-type]
            fields_set if fields_set is not None else frozenset(),
        )
    )
    cleaned = _clean_security_input(effective)
    has_active_vouchers = any(
        tx.transaction_pk is not None and tx.reversal_transaction_pk is None
        for tx in row.transactions
    )
    if has_active_vouchers and (
        cleaned.account_code != row.account_code
        or cleaned.quantity != row.quantity
        or cleaned.acquisition_cost != row.acquisition_cost
        or cleaned.book_value_adjustment != row.book_value_adjustment
        or cleaned.realized_gain_loss != row.realized_gain_loss
        or cleaned.dividends_received != row.dividends_received
    ):
        raise SecurityStateError(
            "verdipapiret har bokførte bilag i hovedboken, så konto, antall og bokførte beløp "
            "kan ikke endres direkte (bokføringsloven § 13). Registrer en ny hendelse eller "
            "reverser eksisterende hendelser i stedet"
        )
    row.security_type = cleaned.security_type
    row.name = cleaned.name
    row.orgnr = cleaned.orgnr
    row.isin = cleaned.isin
    row.country_code = cleaned.country_code
    row.quantity = cleaned.quantity
    row.acquisition_cost = cleaned.acquisition_cost
    row.account_code = cleaned.account_code
    row.broker_account_number = cleaned.broker_account_number
    row.book_value_adjustment = cleaned.book_value_adjustment
    row.fritaksmetoden_eligible = cleaned.fritaksmetoden_eligible
    row.acquired_on = cleaned.acquired_on
    row.disposed_on = cleaned.disposed_on
    row.realized_gain_loss = cleaned.realized_gain_loss
    row.dividends_received = cleaned.dividends_received
    row.note = cleaned.note
    row.updated_at = utc_now()
    await db.flush()
    return row


async def delete_security(db: AsyncSession, *, company: Company, security_id: int) -> None:
    company = await _lock_open_company(db, company)
    row = await get_security(db, company=company, security_id=security_id, for_update=True)
    if any(tx.transaction_pk is not None for tx in row.transactions):
        raise SecurityStateError(
            "verdipapiret har bokførte bilag i hovedboken og kan ikke slettes "
            "(bokføringsloven § 13). Reverser hendelsene i stedet hvis noe ble ført feil"
        )
    await db.delete(row)
    await db.flush()


# --- FormueValuation CRUD ---------------------------------------------------------


async def _verify_links(
    db: AsyncSession, *, company: Company, security_id: int | None, fixed_asset_id: int | None
) -> None:
    if security_id is not None:
        await get_security(db, company=company, security_id=security_id)
    if fixed_asset_id is not None:
        if not _is_valid_pg_int32(fixed_asset_id):
            raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")
        asset = await db.scalar(
            select(FixedAsset).where(
                FixedAsset.id == fixed_asset_id, FixedAsset.company_id == company.id
            )
        )
        if asset is None:
            raise FixedAssetNotFoundError("finner ikke driftsmidlet i anleggsregisteret")


async def list_formue_valuations(
    db: AsyncSession, *, company: Company, tax_year: int | None = None
) -> list[FormueValuation]:
    query = select(FormueValuation).where(FormueValuation.company_id == company.id)
    if tax_year is not None:
        query = query.where(FormueValuation.tax_year == tax_year)
    return list(
        await db.scalars(
            query.order_by(
                FormueValuation.tax_year.desc(),
                FormueValuation.asset_kind,
                FormueValuation.id,
            )
        )
    )


async def get_formue_valuation(
    db: AsyncSession,
    *,
    company: Company,
    valuation_id: int,
    for_update: bool = False,
) -> FormueValuation:
    if not _is_valid_pg_int32(valuation_id):
        raise FormueValuationNotFoundError("finner ikke den registrerte formuesverdien")
    stmt = select(FormueValuation).where(
        FormueValuation.id == valuation_id, FormueValuation.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise FormueValuationNotFoundError("finner ikke den registrerte formuesverdien")
    return row


async def create_formue_valuation(
    db: AsyncSession,
    *,
    company: Company,
    data: FormueValuationInput,
    created_by_user_id: int | None = None,
) -> FormueValuation:
    company = await _lock_open_company(db, company)
    cleaned = _clean_valuation_input(data)
    await _verify_links(
        db,
        company=company,
        security_id=cleaned.security_id,
        fixed_asset_id=cleaned.fixed_asset_id,
    )
    row = FormueValuation(
        company_id=company.id,
        tax_year=cleaned.tax_year,
        asset_kind=cleaned.asset_kind,
        security_id=cleaned.security_id,
        fixed_asset_id=cleaned.fixed_asset_id,
        label=cleaned.label,
        kommune_nr=cleaned.kommune_nr,
        gnr_bnr=cleaned.gnr_bnr,
        book_value=cleaned.book_value,
        formue_value=cleaned.formue_value,
        note=cleaned.note,
        created_by_user_id=created_by_user_id,
    )
    db.add(row)
    await db.flush()
    return row


def _merge_formue_patch(
    existing: FormueValuation, patch: FormueValuationPatchInput, fields_set: AbstractSet[str]
) -> FormueValuationInput:
    """Merge a partial PATCH onto the locked ``existing`` formue valuation row."""
    return FormueValuationInput(
        tax_year=(
            patch.tax_year
            if "tax_year" in fields_set and patch.tax_year is not None
            else existing.tax_year
        ),
        asset_kind=(
            patch.asset_kind
            if "asset_kind" in fields_set and patch.asset_kind is not None
            else existing.asset_kind
        ),
        security_id=patch.security_id if "security_id" in fields_set else existing.security_id,
        fixed_asset_id=(
            patch.fixed_asset_id if "fixed_asset_id" in fields_set else existing.fixed_asset_id
        ),
        label=(
            patch.label if "label" in fields_set and patch.label is not None else existing.label
        ),
        kommune_nr=patch.kommune_nr if "kommune_nr" in fields_set else existing.kommune_nr,
        gnr_bnr=patch.gnr_bnr if "gnr_bnr" in fields_set else existing.gnr_bnr,
        book_value=(
            patch.book_value
            if "book_value" in fields_set and patch.book_value is not None
            else existing.book_value
        ),
        formue_value=(
            patch.formue_value
            if "formue_value" in fields_set and patch.formue_value is not None
            else existing.formue_value
        ),
        note=patch.note if "note" in fields_set else existing.note,
    )


async def update_formue_valuation(
    db: AsyncSession,
    *,
    company: Company,
    valuation_id: int,
    data: FormueValuationInput | None = None,
    patch: FormueValuationPatchInput | None = None,
    fields_set: AbstractSet[str] | None = None,
) -> FormueValuation:
    if (data is None) == (patch is None):
        raise ValueError("pass either data or patch to update_formue_valuation")
    company = await _lock_open_company(db, company)
    row = await get_formue_valuation(
        db, company=company, valuation_id=valuation_id, for_update=True
    )
    effective = (
        data
        if data is not None
        else _merge_formue_patch(
            row,
            patch,  # type: ignore[arg-type]
            fields_set if fields_set is not None else frozenset(),
        )
    )
    cleaned = _clean_valuation_input(effective)
    await _verify_links(
        db,
        company=company,
        security_id=cleaned.security_id,
        fixed_asset_id=cleaned.fixed_asset_id,
    )
    row.tax_year = cleaned.tax_year
    row.asset_kind = cleaned.asset_kind
    row.security_id = cleaned.security_id
    row.fixed_asset_id = cleaned.fixed_asset_id
    row.label = cleaned.label
    row.kommune_nr = cleaned.kommune_nr
    row.gnr_bnr = cleaned.gnr_bnr
    row.book_value = cleaned.book_value
    row.formue_value = cleaned.formue_value
    row.note = cleaned.note
    row.updated_at = utc_now()
    await db.flush()
    return row


async def delete_formue_valuation(db: AsyncSession, *, company: Company, valuation_id: int) -> None:
    company = await _lock_open_company(db, company)
    row = await get_formue_valuation(
        db, company=company, valuation_id=valuation_id, for_update=True
    )
    await db.delete(row)
    await db.flush()
