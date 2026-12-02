"""CRUD service and tax calculation helpers for owned securities and formue valuations.

Every query filters by ``company.id`` explicitly so another company's record
returns the same 404 as one that never existed (docs/company-isolation.md).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.anlegg.errors import FixedAssetNotFoundError
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.ledger.models import Company
from myntos.domain.verdipapirer.errors import (
    FormueValuationNotFoundError,
    InvalidFormueValuationError,
    InvalidOwnedSecurityError,
    OwnedSecurityNotFoundError,
)
from myntos.domain.verdipapirer.models import (
    FormueAssetKind,
    FormueValuation,
    OwnedSecurity,
    SecurityType,
)

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_QTY_QUANT = Decimal("0.000001")
# Skatteloven § 2-38 sjette ledd: 3 % of exempt dividends is added back as
# taxable income (giving an effective 97 % exemption outside >90 % tax groups).
FRITAKSMETODEN_THREE_PERCENT = Decimal("0.03")

_ORGNR_RE = re.compile(r"^\d{9}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_KOMMUNE_RE = re.compile(r"^\d{4}$")
_ISIN_RE = re.compile(r"^[A-Z0-9]{6,32}$")


@dataclass(frozen=True)
class SecurityInput:
    """Validated fields for creating or updating an owned security."""

    security_type: str
    name: str
    orgnr: str | None = None
    isin: str | None = None
    country_code: str = "NO"
    quantity: Decimal = Decimal("0")
    acquisition_cost: Decimal = ZERO
    account_code: str = "1350"
    fritaksmetoden_eligible: bool = True
    acquired_on: date | None = None
    disposed_on: date | None = None
    realized_gain_loss: Decimal = ZERO
    dividends_received: Decimal = ZERO
    note: str | None = None


@dataclass(frozen=True)
class FormueValuationInput:
    """Validated fields for creating or updating a tax-wealth valuation."""

    tax_year: int
    asset_kind: str
    label: str
    formue_value: Decimal
    book_value: Decimal = ZERO
    security_id: int | None = None
    fixed_asset_id: int | None = None
    kommune_nr: str | None = None
    gnr_bnr: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class FritaksmetodenSummary:
    """AS permanent differences derived from fritaksmetoden-eligible holdings."""

    exempt_dividends: Decimal = ZERO
    taxable_three_percent: Decimal = ZERO
    exempt_realized_gain: Decimal = ZERO
    non_deductible_realized_loss: Decimal = ZERO
    security_count: int = 0

    @property
    def has_adjustments(self) -> bool:
        return any(
            (
                self.exempt_dividends,
                self.taxable_three_percent,
                self.exempt_realized_gain,
                self.non_deductible_realized_loss,
            )
        )


@dataclass(frozen=True)
class FormueEntry:
    """Pure tax-wealth valuation entry passed into skattemelding formue builders."""

    asset_kind: str
    label: str
    book_value: Decimal
    formue_value: Decimal
    kommune_nr: str | None = None
    gnr_bnr: str | None = None


# --- Pure validation & tax helpers ------------------------------------------------


def _money(value: Decimal, label: str, *, signed: bool = False) -> Decimal:
    if not value.is_finite():
        raise InvalidOwnedSecurityError(f"{label} må være et gyldig tall")
    if value != value.quantize(_CENT):
        raise InvalidOwnedSecurityError(f"{label} kan ikke ha brøkdeler av et øre")
    if not signed and value < ZERO:
        raise InvalidOwnedSecurityError(f"{label} kan ikke være negativ")
    return value.quantize(_CENT)


def _formue_money(value: Decimal, label: str) -> Decimal:
    if not value.is_finite():
        raise InvalidFormueValuationError(f"{label} må være et gyldig tall")
    if value != value.quantize(_CENT):
        raise InvalidFormueValuationError(f"{label} kan ikke ha brøkdeler av et øre")
    if value < ZERO:
        raise InvalidFormueValuationError(f"{label} kan ikke være negativ")
    return value.quantize(_CENT)


def _clean_security_input(data: SecurityInput) -> SecurityInput:
    try:
        sec_type = SecurityType(data.security_type).value
    except ValueError:
        raise InvalidOwnedSecurityError(f"ukjent verdipapirtype «{data.security_type}»") from None
    name = data.name.strip()
    if not name:
        raise InvalidOwnedSecurityError("verdipapiret må ha et navn")
    orgnr = re.sub(r"\s+", "", data.orgnr or "") or None
    if orgnr is not None and not _ORGNR_RE.match(orgnr):
        raise InvalidOwnedSecurityError("organisasjonsnummer må bestå av 9 sifre")
    isin = re.sub(r"\s+", "", (data.isin or "").upper()) or None
    if isin is not None and not _ISIN_RE.match(isin):
        raise InvalidOwnedSecurityError("ISIN må bestå av 6 til 32 bokstaver og sifre")
    country_code = (data.country_code or "NO").strip().upper()
    if not _COUNTRY_RE.match(country_code):
        raise InvalidOwnedSecurityError("landkode må være en to-bokstavers ISO-kode (f.eks. NO)")
    if data.quantity < Decimal("0"):
        raise InvalidOwnedSecurityError("antall andeler kan ikke være negativt")
    if data.quantity != data.quantity.quantize(_QTY_QUANT):
        raise InvalidOwnedSecurityError("antall andeler kan ha høyst 6 desimaler")
    quantity = data.quantity.quantize(_QTY_QUANT)
    acquisition_cost = _money(data.acquisition_cost, "kostpris")
    realized_gain_loss = _money(data.realized_gain_loss, "realisert gevinst/tap", signed=True)
    dividends_received = _money(data.dividends_received, "mottatt utbytte")
    account_code = (data.account_code or "1350").strip()
    if not account_code or len(account_code) > 32:
        raise InvalidOwnedSecurityError("oppgi en gyldig regnskapskonto (f.eks. 1350 eller 1810)")
    if (
        data.acquired_on is not None
        and data.disposed_on is not None
        and data.disposed_on < data.acquired_on
    ):
        raise InvalidOwnedSecurityError("realisasjonsdato kan ikke være før anskaffelsesdato")
    note = (data.note or "").strip()[:1000] or None
    return SecurityInput(
        security_type=sec_type,
        name=name[:255],
        orgnr=orgnr,
        isin=isin,
        country_code=country_code,
        quantity=quantity,
        acquisition_cost=acquisition_cost,
        account_code=account_code,
        fritaksmetoden_eligible=bool(data.fritaksmetoden_eligible),
        acquired_on=data.acquired_on,
        disposed_on=data.disposed_on,
        realized_gain_loss=realized_gain_loss,
        dividends_received=dividends_received,
        note=note,
    )


def _clean_valuation_input(data: FormueValuationInput) -> FormueValuationInput:
    if not 2000 <= data.tax_year <= 2100:
        raise InvalidFormueValuationError("inntektsår må være mellom 2000 og 2100")
    try:
        kind = FormueAssetKind(data.asset_kind).value
    except ValueError:
        raise InvalidFormueValuationError(f"ukjent eiendelstype «{data.asset_kind}»") from None
    label = data.label.strip()
    if not label:
        raise InvalidFormueValuationError("formuesverdien må ha en beskrivelse")
    kommune_nr = re.sub(r"\s+", "", data.kommune_nr or "") or None
    if kommune_nr is not None and not _KOMMUNE_RE.match(kommune_nr):
        raise InvalidFormueValuationError("kommunenummer må bestå av 4 sifre")
    gnr_bnr = (data.gnr_bnr or "").strip()[:64] or None
    book_value = _formue_money(data.book_value, "bokført verdi")
    formue_value = _formue_money(data.formue_value, "skattemessig formuesverdi")
    note = (data.note or "").strip()[:1000] or None
    return FormueValuationInput(
        tax_year=data.tax_year,
        asset_kind=kind,
        label=label[:255],
        formue_value=formue_value,
        book_value=book_value,
        security_id=data.security_id,
        fixed_asset_id=data.fixed_asset_id,
        kommune_nr=kommune_nr,
        gnr_bnr=gnr_bnr,
        note=note,
    )


def summarize_fritaksmetoden(
    securities: Sequence[OwnedSecurity], *, year: int
) -> FritaksmetodenSummary:
    """Compute AS fritaksmetoden permanent differences for ``year`` (skatteloven § 2-38).

    For qualifying shares and equity funds held by an aksjeselskap:
    - Dividends received are reversed 100 % as ``tilbakefoeringAvInntektsfoertUtbytte``
      (deduction), and 3 % is added back as ``skattepliktigDelAvUtbytterOgUtdelinger``
      (addition, § 2-38 sjette ledd), yielding an effective 97 % tax exemption.
    - Realized gains are deducted
      (``regnskapsmessigGevinstVedRealisasjonAvFinansielleInstrumenter``).
    - Realized losses are added back
      (``regnskapsmessigTapVedRealisasjonAvFinansielleInstrumenter``).
    """
    dividends = ZERO
    gains = ZERO
    losses = ZERO
    count = 0
    for sec in securities:
        if not sec.fritaksmetoden_eligible:
            continue
        if sec.acquired_on is not None and sec.acquired_on.year > year:
            continue
        if sec.disposed_on is not None and sec.disposed_on.year < year:
            continue
        count += 1
        if sec.dividends_received > ZERO:
            dividends += sec.dividends_received
        realized_in_year = (sec.disposed_on is not None and sec.disposed_on.year == year) or (
            sec.disposed_on is None and sec.realized_gain_loss != ZERO
        )
        if realized_in_year:
            if sec.realized_gain_loss > ZERO:
                gains += sec.realized_gain_loss
            elif sec.realized_gain_loss < ZERO:
                losses += -sec.realized_gain_loss
    three_pct = (dividends * FRITAKSMETODEN_THREE_PERCENT).quantize(_CENT, rounding=ROUND_HALF_UP)
    return FritaksmetodenSummary(
        exempt_dividends=dividends.quantize(_CENT),
        taxable_three_percent=three_pct,
        exempt_realized_gain=gains.quantize(_CENT),
        non_deductible_realized_loss=losses.quantize(_CENT),
        security_count=count,
    )


def to_formue_entries(valuations: Sequence[FormueValuation]) -> tuple[FormueEntry, ...]:
    """Convert ORM formue valuations into pure DTOs for skattemelding builders."""
    return tuple(
        FormueEntry(
            asset_kind=v.asset_kind,
            label=v.label,
            book_value=v.book_value,
            formue_value=v.formue_value,
            kommune_nr=v.kommune_nr,
            gnr_bnr=v.gnr_bnr,
        )
        for v in valuations
    )


# --- OwnedSecurity CRUD -----------------------------------------------------------


async def list_securities(db: AsyncSession, *, company: Company) -> list[OwnedSecurity]:
    return list(
        await db.scalars(
            select(OwnedSecurity)
            .where(OwnedSecurity.company_id == company.id)
            .order_by(OwnedSecurity.name, OwnedSecurity.id)
        )
    )


async def get_security(db: AsyncSession, *, company: Company, security_id: int) -> OwnedSecurity:
    row = await db.scalar(
        select(OwnedSecurity).where(
            OwnedSecurity.id == security_id, OwnedSecurity.company_id == company.id
        )
    )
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
    return row


async def update_security(
    db: AsyncSession,
    *,
    company: Company,
    security_id: int,
    data: SecurityInput,
) -> OwnedSecurity:
    row = await get_security(db, company=company, security_id=security_id)
    cleaned = _clean_security_input(data)
    row.security_type = cleaned.security_type
    row.name = cleaned.name
    row.orgnr = cleaned.orgnr
    row.isin = cleaned.isin
    row.country_code = cleaned.country_code
    row.quantity = cleaned.quantity
    row.acquisition_cost = cleaned.acquisition_cost
    row.account_code = cleaned.account_code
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
    row = await get_security(db, company=company, security_id=security_id)
    await db.delete(row)
    await db.flush()


# --- FormueValuation CRUD ---------------------------------------------------------


async def _verify_links(
    db: AsyncSession, *, company: Company, security_id: int | None, fixed_asset_id: int | None
) -> None:
    if security_id is not None:
        await get_security(db, company=company, security_id=security_id)
    if fixed_asset_id is not None:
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
    db: AsyncSession, *, company: Company, valuation_id: int
) -> FormueValuation:
    row = await db.scalar(
        select(FormueValuation).where(
            FormueValuation.id == valuation_id, FormueValuation.company_id == company.id
        )
    )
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


async def update_formue_valuation(
    db: AsyncSession,
    *,
    company: Company,
    valuation_id: int,
    data: FormueValuationInput,
) -> FormueValuation:
    row = await get_formue_valuation(db, company=company, valuation_id=valuation_id)
    cleaned = _clean_valuation_input(data)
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
    row = await get_formue_valuation(db, company=company, valuation_id=valuation_id)
    await db.delete(row)
    await db.flush()
