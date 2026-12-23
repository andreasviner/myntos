"""Pydantic request and response schemas for Årsregnskap (RR-0002) routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, field_validator

from myntos.core.amount_parse import parse_optional_decimal, parse_optional_int

INT_NOTE_AMOUNT_KEYS: frozenset[str] = frozenset(
    {
        "egne_aksjer_antall",
        "bundne_bankinnskudd",
        "gjeld_over_fem_aar",
        "pantstillelser_gjeld",
        "pantsatte_eiendeler_verdi",
        "garantiforpliktelser",
        "laan_til_styret",
        "laan_til_daglig_leder",
        "sikkerhet_styret",
        "sikkerhet_daglig_leder",
    }
)
DECIMAL_NOTE_AMOUNT_KEYS: frozenset[str] = frozenset(
    {
        "antall_aarsverk",
        "laan_rentesats_styret",
        "laan_rentesats_daglig_leder",
    }
)


def validate_aarsregnskap_note_amounts(notes: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize numeric fields in ``notes`` via the shared strict parser."""
    normalized = dict(notes)
    for key in INT_NOTE_AMOUNT_KEYS:
        if key not in normalized:
            continue
        raw_val = normalized[key]
        if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
            continue
        try:
            normalized[key] = parse_optional_int(raw_val)
        except ValueError as err:
            raise ValueError(f"ugyldig beløp for {key}: {raw_val!r}") from err
    for key in DECIMAL_NOTE_AMOUNT_KEYS:
        if key not in normalized:
            continue
        raw_val = normalized[key]
        if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
            continue
        try:
            parsed = parse_optional_decimal(raw_val)
        except ValueError as err:
            raise ValueError(f"ugyldig tall for {key}: {raw_val!r}") from err
        normalized[key] = str(parsed) if parsed is not None else None
    return normalized


# --- Response schemas -------------------------------------------------------


class FindingResponse(BaseModel):
    severity: str
    code: str
    message: str


class StatementLineResponse(BaseModel):
    key: str
    label: str
    kind: str
    section: str
    orid_current: int | None
    orid_prior: int | None
    current: int
    prior: int | None
    note_ref: str | None
    editable_prior: bool
    accounts: list[str]


class AccountMappingAssignmentResponse(BaseModel):
    account_number: str
    description: str
    statement: str
    default_key: str
    mapped_key: str
    is_custom: bool
    amount: int


class LineOptionResponse(BaseModel):
    key: str
    label: str


class ShareholderSummaryResponse(BaseModel):
    name: str
    shares: int
    ownership_percent: Decimal
    share_class: str


class FixedAssetNoteResponse(BaseModel):
    tangible_opening_cost: int
    tangible_additions: int
    tangible_disposals: int
    tangible_closing_cost: int
    tangible_year_depreciation: int
    tangible_accumulated_depreciation: int
    tangible_carrying_value: int
    intangible_opening_cost: int
    intangible_additions: int
    intangible_disposals: int
    intangible_closing_cost: int
    intangible_year_depreciation: int
    intangible_accumulated_depreciation: int
    intangible_carrying_value: int


class ResolvedNotesResponse(BaseModel):
    regnskapsprinsipper: str
    usikkerhet_fortsatt_drift: bool
    usikkerhet_fortsatt_drift_tekst: str
    antall_aarsverk: Decimal
    har_otp_plikt: bool
    otp_tekst: str
    lonn_aarets: int
    lonn_fjoraarets: int | None
    arbeidsgiveravgift_aarets: int
    arbeidsgiveravgift_fjoraarets: int | None
    pensjon_aarets: int
    pensjon_fjoraarets: int | None
    andre_ytelser_aarets: int
    andre_ytelser_fjoraarets: int | None
    sum_lonnskostnad_aarets: int
    sum_lonnskostnad_fjoraarets: int | None
    lonnskostnad_fritekst: str
    aksjekapital_tekst: str
    antall_aksjer: int | None
    paalydende: Decimal | None
    aksjonaerer: list[ShareholderSummaryResponse]
    egne_aksjer_antall: int
    anleggsmidler: FixedAssetNoteResponse
    anleggsmidler_fritekst: str
    bundne_bankinnskudd: int
    gjeld_over_fem_aar: int
    pantstillelser_gjeld: int
    pantsatte_eiendeler_verdi: int
    garantiforpliktelser: int
    gjeld_fritekst: str
    laan_til_styret: int
    laan_til_daglig_leder: int
    sikkerhet_styret: int
    sikkerhet_daglig_leder: int
    laan_rentesats_styret: Decimal | None
    laan_rentesats_daglig_leder: Decimal | None
    laan_vilkaar_styret: str
    laan_vilkaar_daglig_leder: str
    laan_fritekst: str
    egenkapital_ib: int
    egenkapital_aarsresultat: int
    egenkapital_utbytte: int
    egenkapital_andre_endringer: int
    egenkapital_ub: int
    skatt_tekst: str
    ytterligere_opplysninger: str
    egendefinerte_noter: list[dict[str, str]]


class DraftSettingsResponse(BaseModel):
    small_company: bool
    is_parent: bool
    consolidated: bool
    winding_up_accounts: bool
    auditor_elected_out: bool
    prepared_by_external_accountant: bool
    external_accountant_assistance: bool
    approval_date: date | None
    confirming_representative: str | None
    contact_email: str | None
    board_meeting_date: date | None
    board_place: str | None
    board_members: list[dict[str, Any]]
    general_meeting_date: date | None
    general_meeting_place: str | None
    general_meeting_chair: str | None
    general_meeting_cosigner: str | None
    dividend_proposed: Decimal
    prior_year_overrides: dict[str, int]
    account_mapping: dict[str, str]


class FilingDocumentResponse(BaseModel):
    id: int
    document_type: str
    filename: str
    content_type: str
    byte_size: int
    sha256: str
    fetched_at: datetime


class AarsregnskapFilingResponse(BaseModel):
    id: int
    year: int
    status: str
    auth_method: str
    altinn_instance_id: str | None
    hovedskjema_data_id: str | None
    underskjema_data_id: str | None
    altinn_portal_url: str | None
    content_hash: str
    stale: bool
    aarsresultat: Decimal
    sum_eiendeler: Decimal
    sum_egenkapital: Decimal
    fastsettelsedato: date | None
    bekreftende_representant: str | None
    validation_issues: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    signed_by_name: str | None
    created_at: datetime
    locked_at: datetime | None
    signed_at: datetime | None
    receipt_received_at: datetime | None
    error: str | None
    documents: list[FilingDocumentResponse]


class AarsregnskapOverviewResponse(BaseModel):
    company_id: int
    orgnr: str | None
    company_name: str
    organisation_form: str | None
    year: int
    start_date: date
    end_date: date
    year_closed: bool
    has_prior_year_in_books: bool
    uses_prior_year_overrides: bool
    brreg_last_submitted_year: int | None = None
    driftsinntekter: int
    driftsresultat: int
    resultat_for_skatt: int
    skattekostnad: int
    aarsresultat: int
    sum_anleggsmidler: int
    sum_omlopsmidler: int
    sum_eiendeler: int
    sum_innskutt_egenkapital: int
    sum_opptjent_egenkapital: int
    sum_egenkapital: int
    sum_langsiktig_gjeld: int
    sum_kortsiktig_gjeld: int
    sum_gjeld: int
    sum_egenkapital_og_gjeld: int
    balance_diff: int
    rounding_adjustment: int
    content_hash: str
    result_lines: list[StatementLineResponse]
    disposition_lines: list[StatementLineResponse]
    balance_asset_lines: list[StatementLineResponse]
    balance_equity_liability_lines: list[StatementLineResponse]
    off_balance_lines: list[StatementLineResponse]
    account_assignments: list[AccountMappingAssignmentResponse]
    available_result_lines: list[LineOptionResponse]
    available_balance_lines: list[LineOptionResponse]
    draft: DraftSettingsResponse
    notes: ResolvedNotesResponse
    findings: list[FindingResponse]
    blocked: bool
    submission_available: bool
    systembruker_available: bool
    systembruker_approved: bool
    id_porten_available: bool
    id_porten_logged_in: bool
    filings: list[AarsregnskapFilingResponse]


# --- Request payloads -------------------------------------------------------


class BoardMemberInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(default="Styremedlem", max_length=60)


class SaveDraftPayload(BaseModel):
    aar: int = Field(ge=1980, le=2100)
    small_company: bool | None = None
    is_parent: bool | None = None
    consolidated: bool | None = None
    winding_up_accounts: bool | None = None
    auditor_elected_out: bool | None = None
    prepared_by_external_accountant: bool | None = None
    external_accountant_assistance: bool | None = None
    approval_date: date | None = None
    confirming_representative: str | None = Field(default=None, max_length=70)
    contact_email: str | None = Field(default=None, max_length=70)
    board_meeting_date: date | None = None
    board_place: str | None = Field(default=None, max_length=120)
    board_members: list[BoardMemberInput] | None = None
    general_meeting_date: date | None = None
    general_meeting_place: str | None = Field(default=None, max_length=120)
    general_meeting_chair: str | None = Field(default=None, max_length=120)
    general_meeting_cosigner: str | None = Field(default=None, max_length=120)
    dividend_proposed: Decimal | None = Field(default=None, ge=Decimal("0"))
    prior_year_overrides: dict[str, int | None] | None = None
    account_mapping: dict[str, str | None] | None = None
    notes: dict[str, Any] | None = None

    @field_validator("notes", mode="after")
    @classmethod
    def _validate_notes_amounts(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return validate_aarsregnskap_note_amounts(value)


class FetchBrregPayload(BaseModel):
    aar: int = Field(ge=1980, le=2100)


class AarsregnskapImportResponse(BaseModel):
    source: str
    source_year: int | None
    lines_imported: int
    notes: list[str]
    overview: AarsregnskapOverviewResponse


class PreparePayload(BaseModel):
    aar: int = Field(ge=1980, le=2100)
    aarsresultat: int
    sum_eiendeler: int
    bekreftet: bool
    laas: bool = True
    legg_ved_pdf: bool = True


class SendWithIdPortenPayload(BaseModel):
    aar: int = Field(ge=1980, le=2100)
    aarsresultat: int
    sum_eiendeler: int
    bekreftet: bool
    laas: bool = True
    signer_direkte: bool = False
    legg_ved_pdf: bool = True


class SignFilingPayload(BaseModel):
    bekreftet: bool
    sjekk_endringer: bool = True
