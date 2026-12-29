"""Shared constants, dataclasses, and basic validators for travel claims and kjørebok."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc
from myntos.domain.arsoppgjor.closing import CLOSING_ACCOUNTS
from myntos.domain.laan.service._common import is_enk as is_enk
from myntos.domain.ledger.chart import (
    ENK_PRIVATE_CAR_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
)
from myntos.domain.ledger.errors import CompanyNotFoundError, InvalidAmountError
from myntos.domain.ledger.lookups import MAX_EXPLANATION as MAX_EXPLANATION
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ORE, ZERO
from myntos.domain.reise.errors import InvalidTravelClaimError
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TrackingSource
from myntos.domain.reise.rates import DiettType, RateScheme

MAX_CLAIMANT_NAME = 200
MAX_TITLE = 255
MAX_PURPOSE = 500
MAX_DESTINATION = 255
MAX_PLACE = 255
MAX_DESCRIPTION = 255
MAX_VEHICLE_REG = 32
MIN_EXPLANATION = 10

# Largest single line amount (1 trillion NOK) and total claim cap so quantization,
# Decimal arithmetic, and ledger posting (MAX_DECIMAL_EXPONENT=15) never overflow.
MAX_TRAVEL_AMOUNT = Decimal("999999999999.99")
MAX_CLAIM_TOTAL_AMOUNT = Decimal("999999999999999.99")
# Column bounds matching TravelClaimItem.exchange_rate (Numeric(14, 6)) and
# TravelClaimItem.odometer_start / odometer_end (Numeric(12, 1)).
MAX_EXCHANGE_RATE = Decimal("99999999.999999")
MAX_ODOMETER = Decimal("99999999999.9")

# Deductible domestic purchase VAT codes allowed on receipt outlays (utlegg),
# alongside "0" (no VAT / non-deductible food, tolls, foreign receipts).
ALLOWED_OUTLAY_TAX_CODES: frozenset[str] = frozenset({NO_VAT_CODE, "1", "11", "12", "13"})

_FORBIDDEN_OUTLAY_ACCOUNTS: frozenset[str] = (
    frozenset({INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT, ENK_PRIVATE_CAR_ACCOUNT}) | CLOSING_ACCOUNTS
)

_RATE_QUANT = Decimal("0.000001")
_MAX_PG_INT32 = 2_147_483_647
_NUL_BYTE_ERROR = "feltet inneholder ugyldige tegn"


def _is_valid_pg_int32(value: int) -> bool:
    """Return whether ``value`` is a positive signed 32-bit int valid for PG ``INT4`` PKs."""
    return not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _reject_nul(value: str | None) -> None:
    """Reject PostgreSQL-illegal UTF-8 NUL bytes (``\\x00``) before any DB write."""
    if value is not None and "\x00" in value:
        raise InvalidTravelClaimError(_NUL_BYTE_ERROR)


def _normalize_utc(value: datetime | None) -> datetime | None:
    """Normalise an optional timestamp to UTC-aware ``datetime`` for ``TIMESTAMPTZ`` storage."""
    if value is None:
        return None
    return as_utc(value).astimezone(UTC)


async def _reload_open_company(db: AsyncSession, company: Company) -> Company:
    """Re-read ``company`` after I/O with ``populate_existing=True`` and refuse closed books."""
    fresh = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if fresh is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return fresh


def normalise_vehicle_reg(raw: str | None) -> str | None:
    """Normalise a Norwegian vehicle registration identifier (e.g. 'ev 12345' -> 'EV12345')."""
    if raw is None:
        return None
    _reject_nul(raw)
    cleaned = "".join(raw.upper().split())
    if not cleaned:
        return None
    if len(cleaned) > MAX_VEHICLE_REG:
        raise InvalidTravelClaimError(f"registreringsnummer kan være høyst {MAX_VEHICLE_REG} tegn")
    return cleaned


# --- Input & output dataclasses --------------------------------------------------


@dataclass(frozen=True)
class ClaimItemInput:
    """Validated request shape for one line item on a travel claim."""

    item_kind: ItemKind
    occurred_on: date
    description: str = ""
    from_place: str | None = None
    to_place: str | None = None
    vehicle_reg: str | None = None
    km: Decimal | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    odometer_start: Decimal | None = None
    odometer_end: Decimal | None = None
    tracking_source: TrackingSource = TrackingSource.MANUAL
    project_id: int | None = None
    passengers: int = 0
    trailer: bool = False
    off_road: bool = False
    diett_type: DiettType | None = None
    country_code: str | None = None
    quantity: int = 1
    breakfast_covered: bool = False
    lunch_covered: bool = False
    dinner_covered: bool = False
    gross_amount: Decimal | None = None
    currency: str = "NOK"
    foreign_amount: Decimal | None = None
    exchange_rate: Decimal | None = None
    tax_code: str | None = None
    account_number: str | None = None


@dataclass(frozen=True)
class ClaimInput:
    """Validated request shape for creating a travel claim or kjørebok."""

    claim_type: ClaimType
    claimant_name: str
    title: str
    items: tuple[ClaimItemInput, ...]
    employee_id: int | None = None
    purpose: str | None = None
    departure_at: datetime | None = None
    return_at: datetime | None = None
    destination: str | None = None
    rate_scheme: RateScheme = RateScheme.SKATTEETATEN_TREKKFRI


@dataclass(frozen=True)
class AppendTripInput:
    """Input for appending one business drive (GPS or manual) to a draft claim."""

    occurred_on: date
    from_place: str
    to_place: str
    km: Decimal
    purpose: str
    claimant_name: str
    vehicle_reg: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    odometer_start: Decimal | None = None
    odometer_end: Decimal | None = None
    tracking_source: TrackingSource = TrackingSource.MANUAL
    project_id: int | None = None
    passengers: int = 0
    trailer: bool = False
    off_road: bool = False
    toll_amount: Decimal | None = None
    rate_scheme: RateScheme = RateScheme.SKATTEETATEN_TREKKFRI
    employee_id: int | None = None
    claim_id: int | None = None


@dataclass(frozen=True)
class ClaimUpdateInput:
    """Partial update payload for a draft travel claim."""

    claimant_name: str | None = None
    employee_id: int | None = None
    clear_employee_id: bool = False
    title: str | None = None
    purpose: str | None = None
    clear_purpose: bool = False
    departure_at: datetime | None = None
    clear_departure_at: bool = False
    return_at: datetime | None = None
    clear_return_at: bool = False
    destination: str | None = None
    clear_destination: bool = False
    rate_scheme: RateScheme | None = None
    items: tuple[ClaimItemInput, ...] | None = None


@dataclass(frozen=True)
class ClaimAttachmentView:
    """One receipt attached to a booked travel claim's voucher."""

    id: int
    filename: str
    content_type: str
    byte_size: int


@dataclass(frozen=True)
class ClaimItemView:
    """One persisted line item read back for API responses and PDF rendering."""

    id: int
    line_no: int
    item_kind: ItemKind
    occurred_on: date
    description: str
    from_place: str | None
    to_place: str | None
    vehicle_reg: str | None
    km: Decimal | None
    passengers: int
    trailer: bool
    off_road: bool
    diett_type: DiettType | None
    country_code: str | None
    quantity: int
    breakfast_covered: bool
    lunch_covered: bool
    dinner_covered: bool
    gross_amount: Decimal
    currency: str
    foreign_amount: Decimal | None
    exchange_rate: Decimal | None
    tax_code: str | None
    account_number: str
    tax_free_amount: Decimal
    taxable_amount: Decimal
    started_at: datetime | None = None
    ended_at: datetime | None = None
    odometer_start: Decimal | None = None
    odometer_end: Decimal | None = None
    tracking_source: TrackingSource = TrackingSource.MANUAL
    project_id: int | None = None


@dataclass(frozen=True)
class AutopassImportResult:
    """Outcome of appending AutoPASS / bompenger CSV rows to a draft travel claim."""

    claim_id: int
    imported_count: int
    skipped_count: int
    added_amount: Decimal
    warnings: tuple[str, ...]
    claim: ClaimView


@dataclass(frozen=True)
class ClaimView:
    """Full travel claim read back with linked voucher numbers, actors, and receipts."""

    id: int
    company_id: int
    claim_number: int
    claim_type: ClaimType
    status: ClaimStatus
    journal: str
    employee_id: int | None
    payroll_run_id: int | None
    claimant_name: str
    title: str
    purpose: str | None
    departure_at: datetime | None
    return_at: datetime | None
    destination: str | None
    rate_scheme: RateScheme
    total_amount: Decimal
    tax_free_amount: Decimal
    taxable_amount: Decimal
    transaction_id: int | None
    voucher_no: str | None
    payout_transaction_id: int | None
    payout_voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    payout_reversal_transaction_id: int | None
    payout_reversal_voucher_no: str | None
    approved_by_id: int | None
    approved_by_name: str | None
    approved_at: datetime | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    items: list[ClaimItemView]
    attachments: list[ClaimAttachmentView]


@dataclass(frozen=True)
class VehicleKmStatus:
    """Annual ENK kjørebok mileage status for one vehicle."""

    vehicle_reg: str | None
    booked_km: Decimal
    draft_km: Decimal
    booked_amount: Decimal
    cap_km: Decimal
    remaining_km: Decimal
    percent_used: Decimal
    approaching_cap: bool
    cap_reached: bool


@dataclass(frozen=True)
class KjorebokStatusView:
    """Company-level ENK kjørebok status for one calendar year."""

    company_id: int
    year: int
    is_enk: bool
    km_rate: Decimal
    cap_km: Decimal
    total_booked_km: Decimal
    total_draft_km: Decimal
    total_booked_amount: Decimal
    vehicles: list[VehicleKmStatus]


# --- Basic helpers ---------------------------------------------------------------


def _clean_text(value: str | None, *, field: str, max_len: int, required: bool) -> str | None:
    _reject_nul(value)
    text = (value or "").strip()
    if not text:
        if required:
            raise InvalidTravelClaimError(f"{field} må fylles ut")
        return None
    if len(text) > max_len:
        raise InvalidTravelClaimError(f"{field} kan være høyst {max_len} tegn")
    return text


def _check_positive_money(value: Decimal | None, *, field: str) -> Decimal:
    if value is None or not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAmountError(f"{field} må være et desimaltall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError(f"{field} kan ikke ha brøkdeler av et øre")
    if value <= ZERO:
        raise InvalidAmountError(f"{field} må være større enn null")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT or value > MAX_TRAVEL_AMOUNT:
        raise InvalidAmountError(f"{field} er for stort")
    return value.quantize(ORE)


async def _has_open_attestering(db: AsyncSession, company: Company, claim_id: int) -> bool:
    """Whether ``claim_id`` currently has a pending/partial attestering request."""
    from myntos.domain.attestering.models import (
        AttesteringRequest,
        DocumentKind,
        RequestStatus,
    )

    found = await db.scalar(
        select(AttesteringRequest.id).where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == DocumentKind.REISE.value,
            AttesteringRequest.document_id == claim_id,
            AttesteringRequest.status.in_(
                (RequestStatus.VENTER.value, RequestStatus.DELVIS_GODKJENT.value)
            ),
        )
    )
    return found is not None
