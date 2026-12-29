"""Pydantic request and response schemas for aksjeeierbok and RF-1086 filings."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator

from myntos.aksjonaer._bounds import MAX_DB_INT32
from myntos.aksjonaer.codes import EventLineRole

PgId = Annotated[int, Field(ge=1, le=MAX_DB_INT32)]


def _reject_nul(value: str | None) -> str | None:
    if value is not None and "\x00" in value:
        raise ValueError("feltet inneholder ugyldige tegn")
    return value


def _contains_nul(value: Any, *, depth: int = 0) -> bool:
    if depth > 6:
        return False
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(
            _contains_nul(k, depth=depth + 1) or _contains_nul(v, depth=depth + 1)
            for k, v in value.items()
        )
    if isinstance(value, list | tuple):
        return any(_contains_nul(item, depth=depth + 1) for item in value)
    return False


def _reject_nul_in_details(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is not None and _contains_nul(value):
        raise ValueError("feltet inneholder ugyldige tegn")
    return value


# --- Response models --------------------------------------------------------------


class FindingResponse(BaseModel):
    severity: str
    code: str
    message: str


class ClassSnapshotResponse(BaseModel):
    shares: int
    par_value: Decimal
    share_capital: Decimal
    paid_in_capital: Decimal
    paid_in_premium: Decimal


class ShareEventLineResponse(BaseModel):
    id: int
    shareholder_id: int
    shareholder_name: str
    role: str
    shares: int
    amount: Decimal | None
    paid_in_premium: Decimal | None
    withholding_tax: Decimal | None
    withholding_tax_rate: int | None
    withholding_tax_country: str | None
    counterparty_national_id_masked: str | None
    counterparty_orgnr: str | None


class ShareEventResponse(BaseModel):
    id: int
    company_id: int
    share_class_id: int
    share_class_code: str
    event_type: str
    subtype: str | None
    event_date: date
    description: str | None
    total_shares: int | None
    par_value_after: Decimal | None
    total_amount: Decimal | None
    premium_amount: Decimal | None
    amount_per_share: Decimal | None
    details: dict[str, Any] | None = None
    lines: list[ShareEventLineResponse]


class ShareholderHoldingResponse(BaseModel):
    shareholder_id: int
    kind: str
    name: str
    national_id_masked: str | None
    has_national_id: bool
    orgnr: str | None
    foreign_id: str | None
    country_code: str
    is_own_shares: bool
    opening_shares: int
    closing_shares: int
    ownership_percent: Decimal
    dividends_total: Decimal


class ShareClassYearResponse(BaseModel):
    id: int
    company_id: int
    code: str
    name: str
    isin: str | None
    opening_year: int | None
    opening_shares: int
    opening_par_value: Decimal
    opening_share_capital: Decimal
    opening_paid_in_capital: Decimal
    opening_paid_in_premium: Decimal
    opening: ClassSnapshotResponse
    closing: ClassSnapshotResponse
    liquidated: bool
    blocked: bool
    findings: list[FindingResponse]
    shareholders: list[ShareholderHoldingResponse]


class ShareClassResponse(BaseModel):
    id: int
    company_id: int
    code: str
    name: str
    isin: str | None
    opening_year: int | None
    opening_shares: int
    opening_par_value: Decimal
    opening_share_capital: Decimal
    opening_paid_in_capital: Decimal
    opening_paid_in_premium: Decimal


class ShareholderResponse(BaseModel):
    id: int
    company_id: int
    kind: str
    name: str
    national_id_masked: str | None
    has_national_id: bool
    orgnr: str | None
    foreign_id: str | None
    address: str | None
    postal_code: str | None
    city: str | None
    country_code: str
    email: str | None
    is_own_shares: bool
    opening_holdings: dict[str, int]


class AksjonaerFilingDocumentResponse(BaseModel):
    document_type: str
    filename: str
    content_type: str
    byte_size: int
    fetched_at: datetime


class AksjonaerFilingResponse(BaseModel):
    id: int
    company_id: int
    share_class_id: int | None
    share_class_code: str
    year: int
    status: str
    underskjema_count: int
    hovedskjema_id: str | None
    leveranse_referanse: str | None
    dialog_id: str | None
    forsendelse_id: str | None
    contact_email: str | None
    contact_name: str | None
    findings: list[FindingResponse]
    submitted_at: datetime
    error: str | None
    documents: list[AksjonaerFilingDocumentResponse]


class AksjonaerCodesResponse(BaseModel):
    share_classes: dict[str, str]
    utbytte_subtypes: dict[str, str]
    emisjon_subtypes: dict[str, str]
    overdragelse_subtypes: dict[str, str]
    fondsemisjon_subtypes: dict[str, str]
    kapitalforhoyelse_palydende_subtypes: dict[str, str]
    kapitalnedsettelse_subtypes: dict[str, str]
    likvidasjon_subtypes: dict[str, str]
    fusjon_tilgang_subtypes: dict[str, str]
    fisjon_tilgang_subtypes: dict[str, str]
    fusjon_avgang_subtypes: dict[str, str]
    fisjon_avgang_subtypes: dict[str, str]
    utfisjonering_subtypes: dict[str, str]
    klasseendring_subtypes: dict[str, str]
    tilbakebetaling_kapital_subtypes: dict[str, str]


class RegisterRoleCandidateResponse(BaseModel):
    name: str
    role_code: str
    role_description: str
    group: str
    orgnr: str | None = None
    kind: Literal["person", "selskap"]


class RegisterPrefillResponse(BaseModel):
    fetched_at: datetime
    established_on: date | None
    registered_in_foretaksregisteret_on: date | None
    share_capital: Decimal | None
    currency: str | None
    shares: int | None
    par_value: Decimal | None
    par_value_exact: bool
    newly_founded_in_year: bool
    role_candidates: list[RegisterRoleCandidateResponse]


class BookedDividendHintResponse(BaseModel):
    id: int
    decision_date: date
    fiscal_year: int
    kind: str
    total_amount: Decimal
    notes: str | None = None


class AksjonaerYearResponse(BaseModel):
    company_id: int
    company_name: str
    orgnr: str | None
    organisation_form: str | None
    year: int
    submission_available: bool
    systembruker_approved: bool
    contact_email_default: str | None
    contact_name_default: str | None
    contact_role_default: str | None = None
    contact_phone_default: str | None = None
    company_opening_capital: Decimal
    company_closing_capital: Decimal
    ledger_share_capital: Decimal | None
    classes: list[ShareClassYearResponse]
    shareholders: list[ShareholderResponse]
    events: list[ShareEventResponse]
    findings: list[FindingResponse]
    blocked: bool
    filings: list[AksjonaerFilingResponse]
    codes: AksjonaerCodesResponse
    register_prefill: RegisterPrefillResponse | None = None
    booked_dividends: list[BookedDividendHintResponse] = Field(default_factory=list)


class PrefillResultResponse(BaseModel):
    company_id: int
    year: int
    oppgave_status: str | None
    share_classes_imported: int
    shareholders_imported: int


class RegisterPrefillImportResponse(BaseModel):
    company_id: int
    year: int
    register_prefill: RegisterPrefillResponse
    share_class_created: bool
    share_class: ShareClassResponse | None = None


# --- Request models ---------------------------------------------------------------


class CreateShareClassBody(BaseModel):
    code: str = Field(default="01", min_length=2, max_length=2)
    name: str = Field(default="Ordinære aksjer", min_length=1, max_length=80)
    isin: str | None = Field(default=None, max_length=35)
    opening_year: int | None = Field(default=None, ge=1900, le=2100)
    opening_shares: int = Field(default=0, ge=0)
    opening_par_value: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    opening_share_capital: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    opening_paid_in_capital: Decimal = Field(default=Decimal("0.00"))
    opening_paid_in_premium: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))

    @field_validator("code", "name", "isin")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class UpdateShareClassBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    isin: str | None = Field(default=None, max_length=35)
    clear_isin: bool = False
    opening_year: int | None = Field(default=None, ge=1900, le=2100)
    clear_opening_year: bool = False
    opening_shares: int | None = Field(default=None, ge=0)
    opening_par_value: Decimal | None = Field(default=None, ge=Decimal("0"))
    opening_share_capital: Decimal | None = Field(default=None, ge=Decimal("0"))
    opening_paid_in_capital: Decimal | None = None
    opening_paid_in_premium: Decimal | None = Field(default=None, ge=Decimal("0"))

    @field_validator("name", "isin")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class CreateShareholderBody(BaseModel):
    kind: Literal["person", "selskap", "utenlandsk"]
    name: str = Field(min_length=1, max_length=150)
    national_id: str | None = Field(default=None, max_length=20)
    orgnr: str | None = Field(default=None, max_length=20)
    foreign_id: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=105)
    postal_code: str | None = Field(default=None, max_length=15)
    city: str | None = Field(default=None, max_length=35)
    country_code: str = Field(default="NO", min_length=2, max_length=2)
    email: str | None = Field(default=None, max_length=150)
    is_own_shares: bool = False
    # Map of share_class_id (as integer) -> opening share count.
    opening_holdings: dict[PgId, int] | None = Field(default=None, max_length=100)

    @field_validator(
        "name",
        "national_id",
        "orgnr",
        "foreign_id",
        "address",
        "postal_code",
        "city",
        "country_code",
        "email",
    )
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class UpdateShareholderBody(BaseModel):
    kind: Literal["person", "selskap", "utenlandsk"] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=150)
    national_id: str | None = Field(default=None, max_length=20)
    orgnr: str | None = Field(default=None, max_length=20)
    foreign_id: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=105)
    postal_code: str | None = Field(default=None, max_length=15)
    city: str | None = Field(default=None, max_length=35)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    email: str | None = Field(default=None, max_length=150)
    is_own_shares: bool | None = None
    opening_holdings: dict[PgId, int] | None = Field(default=None, max_length=100)

    @field_validator(
        "name",
        "national_id",
        "orgnr",
        "foreign_id",
        "address",
        "postal_code",
        "city",
        "country_code",
        "email",
    )
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class CreateEventLineBody(BaseModel):
    shareholder_id: PgId
    role: Literal["mottaker", "avgiver"] = EventLineRole.MOTTAKER.value
    shares: int = Field(default=0, ge=0)
    amount: Decimal | None = None
    paid_in_premium: Decimal | None = None
    withholding_tax: Decimal | None = None
    withholding_tax_rate: int | None = Field(default=None, ge=0, le=100)
    withholding_tax_country: str | None = Field(default=None, max_length=2)
    counterparty_national_id: str | None = Field(default=None, max_length=20)
    counterparty_orgnr: str | None = Field(default=None, max_length=20)

    @field_validator("withholding_tax_country", "counterparty_national_id", "counterparty_orgnr")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class CreateShareEventBody(BaseModel):
    share_class_id: PgId
    event_type: str = Field(min_length=1, max_length=32)
    subtype: str | None = Field(default=None, max_length=32)
    event_date: date
    description: str | None = Field(default=None, max_length=255)
    total_shares: int | None = Field(default=None, ge=0)
    par_value_after: Decimal | None = Field(default=None, ge=Decimal("0"))
    total_amount: Decimal | None = None
    premium_amount: Decimal | None = None
    amount_per_share: Decimal | None = None
    details: dict[str, Any] | None = Field(default=None, max_length=50)
    lines: list[CreateEventLineBody] = Field(default_factory=list, max_length=1000)

    @field_validator("event_type", "subtype", "description")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)

    @field_validator("details")
    @classmethod
    def _no_nul_details(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _reject_nul_in_details(value)


class PrefillBody(BaseModel):
    aar: int = Field(ge=2000, le=2100)


class RegisterPrefillBody(BaseModel):
    aar: int | None = Field(default=None, ge=2000, le=2100)
    opprett_aksjeklasse: bool = False


class SendAksjonaerBody(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    share_class_id: PgId | None = None
    contact_email: str | None = Field(default=None, max_length=150)
    contact_name: str | None = Field(default=None, max_length=150)
    contact_role: str | None = Field(default=None, max_length=40)
    contact_phone: str | None = Field(default=None, max_length=30)
    bekreftet: bool
    # Explicit retry flag to recover an interrupted unconfirmed in-flight send.
    prov_paa_nytt: bool = False

    @field_validator("contact_email", "contact_name", "contact_role", "contact_phone")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)
