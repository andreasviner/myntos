"""Pydantic request and response schemas for ``/api/v1/companies/{id}/reise``."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from myntos.domain.faktura.vat import clean_decimal
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.reise import service
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TrackingSource
from myntos.domain.reise.rates import DiettType, RateScheme


class DiettRateResponse(BaseModel):
    code: DiettType
    label: str
    tax_free: Decimal
    statens: Decimal
    excess: Decimal


class TravelRatesResponse(BaseModel):
    company_id: int
    year: int
    provisional: bool
    foreign_provisional: bool = False
    is_enk: bool
    km_tax_free: Decimal
    km_statens: Decimal
    km_excess: Decimal
    km_passenger_supplement: Decimal
    km_trailer_supplement: Decimal
    km_off_road_supplement: Decimal
    enk_km_cap: Decimal
    nattillegg_ulegitimert: Decimal
    kompensasjonstillegg_utland: Decimal
    meal_deduction_breakfast: Decimal
    meal_deduction_lunch: Decimal
    meal_deduction_dinner: Decimal
    diett: list[DiettRateResponse]


class VehicleKmStatusResponse(BaseModel):
    vehicle_reg: str | None
    booked_km: Decimal
    draft_km: Decimal
    booked_amount: Decimal
    cap_km: Decimal
    remaining_km: Decimal
    percent_used: Decimal
    approaching_cap: bool
    cap_reached: bool


class KjorebokStatusResponse(BaseModel):
    company_id: int
    year: int
    is_enk: bool
    km_rate: Decimal
    cap_km: Decimal
    total_booked_km: Decimal
    total_draft_km: Decimal
    total_booked_amount: Decimal
    vehicles: list[VehicleKmStatusResponse]


class ClaimItemRequest(BaseModel):
    """One line item on a travel claim, outlay report, or ENK kjørebok."""

    item_kind: ItemKind
    occurred_on: date
    description: str = Field(default="", max_length=service.MAX_DESCRIPTION)
    from_place: str | None = Field(default=None, max_length=service.MAX_PLACE)
    to_place: str | None = Field(default=None, max_length=service.MAX_PLACE)
    vehicle_reg: str | None = Field(default=None, max_length=service.MAX_VEHICLE_REG)
    km: Decimal | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    odometer_start: Decimal | None = None
    odometer_end: Decimal | None = None
    tracking_source: TrackingSource = TrackingSource.MANUAL
    project_id: int | None = None
    passengers: int = Field(default=0, ge=0, le=20)
    trailer: bool = False
    off_road: bool = False
    diett_type: DiettType | None = None
    country_code: str | None = Field(default=None, max_length=64)
    quantity: int = Field(default=1, ge=1, le=365)
    breakfast_covered: bool = False
    lunch_covered: bool = False
    dinner_covered: bool = False
    gross_amount: Decimal | None = None
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    foreign_amount: Decimal | None = None
    exchange_rate: Decimal | None = None
    tax_code: str | None = Field(default=None, max_length=16)
    account_number: str | None = Field(default=None, max_length=32)

    def to_domain(self) -> service.ClaimItemInput:
        return service.ClaimItemInput(
            item_kind=self.item_kind,
            occurred_on=self.occurred_on,
            description=self.description,
            from_place=self.from_place,
            to_place=self.to_place,
            vehicle_reg=self.vehicle_reg,
            km=self.km,
            started_at=self.started_at,
            ended_at=self.ended_at,
            odometer_start=self.odometer_start,
            odometer_end=self.odometer_end,
            tracking_source=self.tracking_source,
            project_id=self.project_id,
            passengers=self.passengers,
            trailer=self.trailer,
            off_road=self.off_road,
            diett_type=self.diett_type,
            country_code=self.country_code,
            quantity=self.quantity,
            breakfast_covered=self.breakfast_covered,
            lunch_covered=self.lunch_covered,
            dinner_covered=self.dinner_covered,
            gross_amount=self.gross_amount,
            currency=self.currency,
            foreign_amount=self.foreign_amount,
            exchange_rate=self.exchange_rate,
            tax_code=self.tax_code,
            account_number=self.account_number,
        )


class AppendTripRequest(BaseModel):
    """Append one business drive (GPS or manual) to a monthly ENK kjørebok or AS draft."""

    occurred_on: date
    from_place: str = Field(min_length=1, max_length=service.MAX_PLACE)
    to_place: str = Field(min_length=1, max_length=service.MAX_PLACE)
    km: Decimal = Field(gt=Decimal("0"))
    purpose: str = Field(min_length=1, max_length=service.MAX_DESCRIPTION)
    claimant_name: str | None = Field(default=None, max_length=service.MAX_CLAIMANT_NAME)
    vehicle_reg: str | None = Field(default=None, max_length=service.MAX_VEHICLE_REG)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    odometer_start: Decimal | None = None
    odometer_end: Decimal | None = None
    tracking_source: TrackingSource = TrackingSource.MANUAL
    project_id: int | None = None
    passengers: int = Field(default=0, ge=0, le=20)
    trailer: bool = False
    off_road: bool = False
    toll_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    rate_scheme: RateScheme = RateScheme.SKATTEETATEN_TREKKFRI
    employee_id: int | None = None
    claim_id: int | None = None


class CreateClaimRequest(BaseModel):
    claim_type: ClaimType
    claimant_name: str = Field(min_length=1, max_length=service.MAX_CLAIMANT_NAME)
    employee_id: int | None = None
    title: str = Field(min_length=1, max_length=service.MAX_TITLE)
    purpose: str | None = Field(default=None, max_length=service.MAX_PURPOSE)
    departure_at: datetime | None = None
    return_at: datetime | None = None
    destination: str | None = Field(default=None, max_length=service.MAX_DESTINATION)
    rate_scheme: RateScheme = RateScheme.SKATTEETATEN_TREKKFRI
    items: list[ClaimItemRequest] = Field(min_length=1, max_length=500)


class UpdateClaimRequest(BaseModel):
    claimant_name: str | None = Field(default=None, max_length=service.MAX_CLAIMANT_NAME)
    employee_id: int | None = None
    title: str | None = Field(default=None, max_length=service.MAX_TITLE)
    purpose: str | None = Field(default=None, max_length=service.MAX_PURPOSE)
    departure_at: datetime | None = None
    return_at: datetime | None = None
    destination: str | None = Field(default=None, max_length=service.MAX_DESTINATION)
    rate_scheme: RateScheme | None = None
    items: list[ClaimItemRequest] | None = Field(default=None, max_length=500)


class BookClaimRequest(BaseModel):
    posting_date: date | None = None


class PayoutClaimRequest(BaseModel):
    paid_on: date | None = None
    payment_method: PaymentMethod = PaymentMethod.BANK


class ReverseClaimRequest(BaseModel):
    explanation: str = Field(min_length=1, max_length=service.MAX_EXPLANATION)


class ClaimAttachmentResponse(BaseModel):
    id: int
    filename: str
    content_type: str
    byte_size: int


class ClaimItemResponse(BaseModel):
    id: int
    line_no: int
    item_kind: ItemKind
    occurred_on: date
    description: str
    from_place: str | None
    to_place: str | None
    vehicle_reg: str | None
    km: Decimal | None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    odometer_start: Decimal | None = None
    odometer_end: Decimal | None = None
    tracking_source: TrackingSource = TrackingSource.MANUAL
    project_id: int | None = None
    passengers: int
    trailer: bool
    off_road: bool
    diett_type: DiettType | None
    country_code: str | None = None
    quantity: int
    breakfast_covered: bool
    lunch_covered: bool
    dinner_covered: bool
    gross_amount: Decimal
    currency: str = "NOK"
    foreign_amount: Decimal | None = None
    exchange_rate: Decimal | None = None
    tax_code: str | None
    account_number: str
    tax_free_amount: Decimal
    taxable_amount: Decimal


class ForeignDiettRateResponse(BaseModel):
    code: str
    country: str
    city: str | None
    label: str
    daily_rate: Decimal
    tax_free_hotel: Decimal
    tax_free_day_6_12: Decimal
    statens_day_6_12: Decimal
    excess_day_6_12: Decimal
    tax_free_day_over_12: Decimal
    statens_day_over_12: Decimal
    excess_day_over_12: Decimal


class ForeignDiettListResponse(BaseModel):
    company_id: int
    year: int
    provisional: bool
    kompensasjonstillegg_utland: Decimal
    count: int
    rates: list[ForeignDiettRateResponse]


class ClaimResponse(BaseModel):
    company_id: int
    id: int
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
    items: list[ClaimItemResponse]
    attachments: list[ClaimAttachmentResponse]


class AutopassImportResponse(BaseModel):
    company_id: int
    claim_id: int
    imported_count: int
    skipped_count: int
    added_amount: Decimal
    warnings: list[str]
    claim: ClaimResponse


class ClaimListResponse(BaseModel):
    company_id: int
    journal: str
    is_enk: bool
    claims: list[ClaimResponse]


class ClaimActionResponse(BaseModel):
    company_id: int
    claim: ClaimResponse
    voucher_ids: list[int]
    voucher_nos: list[str]


def build_claim_response(view: service.ClaimView) -> ClaimResponse:
    """Serialize a domain ``ClaimView`` into an API ``ClaimResponse``."""
    return ClaimResponse(
        company_id=view.company_id,
        id=view.id,
        claim_number=view.claim_number,
        claim_type=view.claim_type,
        status=view.status,
        journal=view.journal,
        employee_id=view.employee_id,
        payroll_run_id=view.payroll_run_id,
        claimant_name=view.claimant_name,
        title=view.title,
        purpose=view.purpose,
        departure_at=view.departure_at,
        return_at=view.return_at,
        destination=view.destination,
        rate_scheme=view.rate_scheme,
        total_amount=view.total_amount,
        tax_free_amount=view.tax_free_amount,
        taxable_amount=view.taxable_amount,
        transaction_id=view.transaction_id,
        voucher_no=view.voucher_no,
        payout_transaction_id=view.payout_transaction_id,
        payout_voucher_no=view.payout_voucher_no,
        reversal_transaction_id=view.reversal_transaction_id,
        reversal_voucher_no=view.reversal_voucher_no,
        payout_reversal_transaction_id=view.payout_reversal_transaction_id,
        payout_reversal_voucher_no=view.payout_reversal_voucher_no,
        approved_by_id=view.approved_by_id,
        approved_by_name=view.approved_by_name,
        approved_at=view.approved_at,
        created_by_id=view.created_by_id,
        created_by_name=view.created_by_name,
        created_at=view.created_at,
        items=[
            ClaimItemResponse(
                id=item.id,
                line_no=item.line_no,
                item_kind=item.item_kind,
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
                tracking_source=item.tracking_source,
                project_id=item.project_id,
                passengers=item.passengers,
                trailer=item.trailer,
                off_road=item.off_road,
                diett_type=item.diett_type,
                country_code=item.country_code,
                quantity=item.quantity,
                breakfast_covered=item.breakfast_covered,
                lunch_covered=item.lunch_covered,
                dinner_covered=item.dinner_covered,
                gross_amount=item.gross_amount,
                currency=item.currency,
                foreign_amount=item.foreign_amount,
                exchange_rate=(
                    None if item.exchange_rate is None else clean_decimal(item.exchange_rate)
                ),
                tax_code=item.tax_code,
                account_number=item.account_number,
                tax_free_amount=item.tax_free_amount,
                taxable_amount=item.taxable_amount,
            )
            for item in view.items
        ],
        attachments=[
            ClaimAttachmentResponse(
                id=att.id,
                filename=att.filename,
                content_type=att.content_type,
                byte_size=att.byte_size,
            )
            for att in view.attachments
        ],
    )
