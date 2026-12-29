"""Pydantic request and response schemas for skattemelding endpoints."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

_MAX_MONEY_AMOUNT = Decimal("999999999999999.99")
_MAX_WHOLE_KRONER = 999_999_999_999_999
_MAX_DECIMAL_SCALE = 10
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _reject_control_chars(value: str | None) -> str | None:
    """Reject PostgreSQL-illegal NUL bytes and XML-illegal C0 control characters."""
    if value is not None and _CONTROL_CHARS_RE.search(value):
        raise ValueError("teksten inneholder ugyldige kontrolltegn")
    return value


def _validate_bounded_decimal(
    value: Decimal | None,
    *,
    max_abs: Decimal = _MAX_MONEY_AMOUNT,
    max_scale: int = _MAX_DECIMAL_SCALE,
) -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite():
        raise ValueError("ugyldig beløp")
    exp = value.as_tuple().exponent
    if isinstance(exp, int) and (-exp > max_scale or exp > 15):
        raise ValueError("beløpet er utenfor gyldig tallområde")
    if abs(value) > max_abs:
        raise ValueError("beløpet er utenfor gyldig tallområde")
    return value


class FindingResponse(BaseModel):
    # "feil" stops the check; "merknad" is for reading.
    severity: str
    code: str
    message: str


class PostResponse(BaseModel):
    category: str
    code: str
    name: str
    # As sent: the books' own side, turned round where Skatteetaten subtracts.
    amount: Decimal
    subtracted: bool
    accounts: list[str]


class SaldoResponse(BaseModel):
    key: str
    saldogruppe: str
    label: str
    opening: Decimal
    additions: Decimal
    grants: Decimal
    disposals: Decimal
    basis: Decimal
    depreciation: Decimal
    income: Decimal
    closing: Decimal
    # What is sent: the depreciation as a percentage of the basis.
    rate_percent: Decimal


class LinearAssetResponse(BaseModel):
    key: str
    label: str
    acquired_on: date | None
    disposed_on: date | None
    opening: Decimal
    additions: Decimal
    cost: Decimal
    useful_life_years: int | None
    grants: Decimal
    disposals: Decimal
    basis: Decimal
    depreciation: Decimal
    closing: Decimal


class NonDepreciableAssetResponse(BaseModel):
    key: str
    label: str
    acquired_on: date | None
    disposed_on: date | None
    opening: Decimal
    additions: Decimal
    grants: Decimal
    disposals: Decimal
    basis: Decimal
    closing: Decimal


class SkattemeldingAttachmentResponse(BaseModel):
    id: int
    company_id: int
    year: int
    bilag_attachment_id: int | None
    filename: str
    content_type: str
    byte_size: int
    sha256: str
    created_at: datetime


class SkattemeldingAttachmentListResponse(BaseModel):
    company_id: int
    year: int
    attachments: list[SkattemeldingAttachmentResponse]


class FormueValuationSummaryResponse(BaseModel):
    id: int
    tax_year: int
    asset_kind: str
    label: str
    kommune_nr: str | None
    gnr_bnr: str | None
    book_value: Decimal
    formue_value: Decimal


class FritaksmetodenSummaryResponse(BaseModel):
    exempt_dividends: Decimal
    taxable_three_percent: Decimal
    exempt_realized_gain: Decimal
    non_deductible_realized_loss: Decimal
    security_count: int


class DifferenceResponse(BaseModel):
    type: str
    name: str
    amount: Decimal
    # Added to the result (tillegg) or taken from it (fradrag).
    adds: bool


class FormueResponse(BaseModel):
    with_discount: int
    without_discount: int
    debt: int


class CodeOptionResponse(BaseModel):
    code: str
    name: str


class TempDiffOptionResponse(BaseModel):
    code: str
    name: str
    tilleggskategori: str | None
    adds: bool


class TemporaryDifferenceResponse(BaseModel):
    type: str
    name: str
    tilleggskategori: str | None
    adds: bool
    regnskapsmessig: Decimal | None
    skattemessig: Decimal | None
    regnskapsmessig_forrige: Decimal | None
    skattemessig_forrige: Decimal | None
    beskrivelse: str | None
    forskjell: Decimal
    forskjell_forrige: Decimal
    endring: Decimal


class SkjermingsgrunnlagResponse(BaseModel):
    type: str
    name: str
    opening: Decimal
    closing: Decimal
    average: Decimal
    is_debt: bool


class PersoninntektResponse(BaseModel):
    skjermingsgrunnlag: list[SkjermingsgrunnlagResponse]
    sum_foer_gjeld: Decimal
    sum_etter_gjeld: Decimal
    skjermingsrente: Decimal
    skjermingsfradrag: Decimal
    kapitalinntekt: Decimal
    kapitalkostnad: Decimal
    rentekostnad_foretaksgjeld: Decimal
    antall_maaneder: int
    andel_innehaver: Decimal
    beregnet_personinntekt: Decimal
    tilordnet_innehaver: Decimal
    skjermingsrente_foreloepig: bool = False


class AvvikResponse(BaseModel):
    stage: str
    type: str
    path: str | None
    received: str | None
    computed: str | None


class VeiledningResponse(BaseModel):
    type: str
    text: str | None
    strategy: str | None
    path: str | None
    is_error: bool


class DocumentResponse(BaseModel):
    data_type: str
    filename: str
    content_type: str
    byte_size: int
    fetched_at: datetime


class FilingResponse(BaseModel):
    id: int
    # Every company-scoped answer names its company, which the frontend
    # checks against the one on screen (docs/company-isolation.md).
    company_id: int
    year: int
    status: str
    validation_status: str
    validated_at: datetime
    aarsresultat: Decimal
    skattemessig_resultat: Decimal
    beregnet_skatt: Decimal | None
    has_auditor: bool
    ytelser_til_aksjonaerer: bool
    # Filed early because the company was wound up in the year, and what the
    # person stated the shareholders were paid (whole kroner) when it was.
    forhaandsfastsetting: bool = False
    likvidasjonsvederlag: int | None = None
    # "komplett" or (ENK hand-off default) "ikkeKomplett".
    innsendingstype: str = "komplett"
    # Direct link to skatteetaten.no where an ENK owner finishes personal items.
    skatteetaten_portal_url: str | None = None
    # ENK check answers stored alongside the filing (never fødselsnummer).
    naeringstype: str | None = None
    kommunenummer: str | None = None
    naeringsbeskrivelse: str | None = None
    antall_maaneder: int | None = None
    andel_innehaver: Decimal | None = None
    # Myntos's merknader at the check, and Skatteetaten's answer.
    findings: list[FindingResponse]
    avvik: list[AvvikResponse]
    veiledninger: list[VeiledningResponse]
    reasons: list[str]
    # Whether the books still build what was checked; null where not asked.
    matches_books: bool | None = None
    altinn_instance_id: str | None
    viewer_url: str | None
    submitted_at: datetime | None
    submitted_by_name: str | None
    outcome: str | None
    outcome_text: str | None
    feedback_received_at: datetime | None
    error: str | None
    documents: list[DocumentResponse]


class AsyncValidationJobResponse(BaseModel):
    company_id: int
    year: int
    job_id: str
    status: str
    payload_bytes: int
    poll_url: str
    filing: FilingResponse | None = None
    error: str | None = None


class LandbrukSkattekortSummaryResponse(BaseModel):
    saved: bool
    driftsenhet: str
    kommunenummer: str | None
    jordbrukskonto_aktiv: bool
    jordbruk_utgaaende_saldo: Decimal
    jordbruk_skattemessig_effekt: Decimal
    toemmerkonto_aktiv: bool
    toemmer_utgaaende_saldo: Decimal
    toemmer_skattemessig_effekt: Decimal
    jordbruksfradrag_vilkaar_oppfylt: bool
    jordbruksfradrag_totalt: Decimal
    jordbruksfradrag_innehaver: Decimal
    jordbruksfradrag_ektefelle: Decimal
    ektefelle_andel_prosent: Decimal


class YearResponse(BaseModel):
    company_id: int
    year: int
    supported_years: list[int]
    organisation_form: str | None
    year_closed: bool
    # The year's last day: 31 December, or a wound-up company's last day.
    last_day: date
    is_over: bool
    # The company's last year, filed early as a forhåndsfastsetting; with the
    # payout to the shareholders the books suggest, which the person confirms.
    forhaandsfastsetting: bool
    likvidasjonsvederlag_forslag: Decimal | None
    # The register has deleted the company and no longer lists its roles: every
    # check asks whether it had a revisor (``revisor`` in its body), and the
    # newest filing's ``has_auditor`` is what was answered last.
    revisor_unknown: bool
    # Whether this installation can check and file at all.
    submission_available: bool
    # Whether this AS has an approved Altinn 3 systembruker covering
    # ``app_skd_formueinntekt-skattemelding-v2`` (allowing validation and
    # prior-year fetch without an active ID-porten login; final submission
    # always requires personal ID-porten, and ENK always requires ID-porten).
    systembruker_approved: bool = False
    regnskapsplikt: str
    rules: str | None
    has_auditor: bool | None
    auditor_name: str | None
    posts: list[PostResponse]
    saldi: list[SaldoResponse]
    permanent_differences: list[DifferenceResponse]
    equity_opening: Decimal
    equity_changes: list[DifferenceResponse]
    equity_closing: Decimal
    aarsresultat: Decimal
    tillegg: Decimal
    fradrag: Decimal
    skattemessig_resultat: Decimal
    formue: FormueResponse
    findings: list[FindingResponse]
    blocked: bool
    filings: list[FilingResponse]
    # ENK-specific preview and suggested check inputs (null/empty for AS).
    er_enk: bool = False
    naeringstype_forslag: str | None = None
    naeringstyper: list[CodeOptionResponse] = Field(default_factory=list)
    kommunenummer_forslag: str | None = None
    naeringsbeskrivelse_forslag: str | None = None
    antall_maaneder_forslag: int | None = None
    andel_innehaver_forslag: Decimal | None = None
    personinntekt: PersoninntektResponse | None = None
    # ENK with landbruk add-on: summary of jordbrukskonto, tømmerkonto, and
    # jordbruksfradrag wired into næringsspesifikasjon and personlig skattemelding.
    landbruk_skattekort: LandbrukSkattekortSummaryResponse | None = None
    # Linear and non-depreciable fixed assets outside saldo groups a-j/c2.
    linear_assets: list[LinearAssetResponse] = Field(default_factory=list)
    non_depreciable_assets: list[NonDepreciableAssetResponse] = Field(default_factory=list)
    # Queued PDF attachments (skattemelding-vedlegg) for this year.
    attachments: list[SkattemeldingAttachmentResponse] = Field(default_factory=list)
    # Registered tax formue valuations (distinct from book value) for this year.
    formue_valuations: list[FormueValuationSummaryResponse] = Field(default_factory=list)
    # AS fritaksmetoden permanent-difference summary from owned securities.
    fritaksmetoden: FritaksmetodenSummaryResponse | None = None
    # Payload size limit above which validation runs asynchronously.
    async_threshold_bytes: int = 10 * 1024 * 1024
    # Prior-year carry-forward values (fremførbart underskudd, midlertidige forskjeller, IB EK).
    fremfoert_underskudd: Decimal | None = None
    midlertidige_forskjeller: list[TemporaryDifferenceResponse] = Field(default_factory=list)
    midlertidig_forskjell_endring: Decimal = Decimal("0.00")
    inngaaende_egenkapital_overstyring: Decimal | None = None
    midlertidig_forskjellstyper: list[TempDiffOptionResponse] = Field(default_factory=list)
    prior_import_source: dict[str, Any] = Field(default_factory=dict)


class TemporaryDifferencePayload(BaseModel):
    type: str = Field(min_length=1, max_length=120)
    regnskapsmessig: Decimal | None = None
    skattemessig: Decimal | None = None
    regnskapsmessig_forrige: Decimal | None = None
    skattemessig_forrige: Decimal | None = None
    beskrivelse: str | None = Field(default=None, max_length=255)

    @field_validator("type", "beskrivelse")
    @classmethod
    def _check_text(cls, value: str | None) -> str | None:
        return _reject_control_chars(value)

    @field_validator(
        "regnskapsmessig",
        "skattemessig",
        "regnskapsmessig_forrige",
        "skattemessig_forrige",
    )
    @classmethod
    def _check_amounts(cls, value: Decimal | None) -> Decimal | None:
        return _validate_bounded_decimal(value)


class SavePriorValuesPayload(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    fremfoert_underskudd: Decimal | None = Field(default=None, ge=Decimal("0"))
    inngaaende_egenkapital_overstyring: Decimal | None = None
    midlertidige_forskjeller: list[TemporaryDifferencePayload] | None = Field(
        default=None, max_length=500
    )

    @field_validator("fremfoert_underskudd", "inngaaende_egenkapital_overstyring")
    @classmethod
    def _check_amounts(cls, value: Decimal | None) -> Decimal | None:
        return _validate_bounded_decimal(value)


class FetchPriorSkattemeldingPayload(BaseModel):
    aar: int = Field(ge=2000, le=2100)


class SkattemeldingPriorImportResponse(BaseModel):
    source: str
    source_year: int | None
    saldi_imported: int
    temp_diffs_imported: int
    fremfoert_underskudd: Decimal | None
    inngaaende_egenkapital: Decimal | None
    notes: list[str]
    overview: YearResponse


class ValidationPayload(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    # AS only: «Skal selskapet rapportere opplysninger om ytelser mellom selskap og
    # personlig aksjonær, deltaker eller nærstående til denne», as the
    # skattemelding asks it. Required for AS, ignored for ENK.
    ytelser_til_aksjonaerer: bool | None = None
    # A wound-up AS's last year only: what the shareholders were paid in
    # all when it was dissolved, in whole kroner (likvidasjonsvederlag).
    likvidasjonsvederlag: int | None = Field(default=None, ge=0, le=_MAX_WHOLE_KRONER)
    # A company the register has deleted only, when it no longer lists the
    # roles: whether the company had a revisor.
    revisor: bool | None = None
    # ENK only: industry type from Skatteetaten's naeringstype code list.
    naeringstype: str | None = Field(default=None, max_length=64)
    # ENK only: 4-digit municipality number for the business.
    kommunenummer: str | None = Field(default=None, pattern=r"^\d{4}$")
    # ENK only: short description of the business activity.
    naeringsbeskrivelse: str | None = Field(default=None, max_length=255)
    # ENK only: "ikkeKomplett" (default hand-off to skatteetaten.no) or "komplett".
    innsendingstype: Literal["ikkeKomplett", "komplett"] | None = None
    # ENK only: months operated in the year (1-12, default 12).
    antall_maaneder: int | None = Field(default=None, ge=1, le=12)
    # ENK only: owner's percentage share of profit and personinntekt (0-100, default 100).
    andel_innehaver: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))

    @field_validator("naeringstype", "naeringsbeskrivelse")
    @classmethod
    def _check_text(cls, value: str | None) -> str | None:
        return _reject_control_chars(value)

    @field_validator("andel_innehaver")
    @classmethod
    def _check_share(cls, value: Decimal | None) -> Decimal | None:
        return _validate_bounded_decimal(value, max_abs=Decimal("100"), max_scale=10)


class SubmissionPayload(BaseModel):
    # The figure the person was shown and agreed to: compared exactly.
    skattemessig_resultat: Decimal
    bekreftet: bool
    # Explicit replacement confirmation required when a return for the same year
    # has already been sent/accepted by Skatteetaten.
    erstatning: bool = False

    @field_validator("skattemessig_resultat")
    @classmethod
    def _check_result(cls, value: Decimal) -> Decimal:
        checked = _validate_bounded_decimal(value)
        assert checked is not None  # noqa: S101
        return checked
