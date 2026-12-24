"""Pydantic request/response schemas and query types for the MVA-melding API."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Query
from pydantic import BaseModel, Field

_NaeringQuery = Annotated[
    str | None,
    Query(
        max_length=32,
        description=(
            "Which melding, by its category (``alminnelig``, ``primaernaering`` or "
            "``omvendtAvgiftsplikt``). Left out, the main melding."
        ),
    ),
]
_Year = Annotated[int, Query(ge=2000, le=2100)]
_Index = Annotated[int, Query(ge=1, le=12)]


class LineResponse(BaseModel):
    mva_kode: str
    description: str
    # "utgaaende" or "inngaaende": which side of the melding the line is on,
    # since a reverse-charge code appears on both.
    side: str
    grunnlag: Decimal | None
    sats_percent: Decimal | None
    merverdiavgift: Decimal
    spesifikasjon: str | None


class BlockerResponse(BaseModel):
    """Something that stops the period being checked or filed, in words."""

    code: str
    message: str


class FindingResponse(BaseModel):
    sti: str
    melding: str
    alvorlighet: str | None
    kode: str | None
    mva_kode: str | None
    detaljer: str | None


class DocumentResponse(BaseModel):
    data_type: str
    filename: str
    content_type: str
    byte_size: int


class ElsewhereResponse(BaseModel):
    """A term recorded as filed from another program («Sendt fra et annet program»)."""

    filed_on: date
    # What the other program filed, when the person said: positive owed,
    # negative a refund. Null when they did not say.
    amount: Decimal | None
    # The old program's settlement voucher the statement was made from, when
    # it was proposed from the SAF-T import.
    voucher_id: int | None
    withdrawn_at: str | None
    # Myntos's figure for the term minus ``amount``. Null without an amount.
    # Within a krone counts as agreeing (``agrees``): some programs round the
    # settlement to whole kroner.
    difference: Decimal | None
    agrees: bool | None


class PaymentResponse(BaseModel):
    """The voucher that paid a filed melding."""

    voucher_id: int
    voucher_no: str
    date: date


class FilingResponse(BaseModel):
    id: int
    company_id: int
    year: int
    termin: int
    period_label: str
    # Which melding: ``alminnelig`` or ``primaernaering``.
    category: str
    status: str
    fastsatt_merverdiavgift: Decimal
    lines: list[LineResponse]
    merknad: str | None
    validation_status: str
    # True when the validation said Skatteetaten would refuse this melding, or
    # when its answer could not be read.
    validation_blocks: bool
    findings: list[FindingResponse]
    validated_at: str
    submitted_at: str | None
    submitted_by_name: str | None
    altinn_instance_id: str | None
    feedback_received_at: str | None
    error: str | None
    payment_kid: str | None
    payment_amount: Decimal | None
    payment_due: date | None
    payment_account: str | None
    settlement_voucher_id: int | None
    # Human-readable bilagsnummer of ``settlement_voucher_id`` when present.
    settlement_voucher_no: str | None = None
    # Populated on ``…/angre`` (withdraw): whether the withdrawn statement had
    # a Myntos-booked settlement voucher, whether it was reversed in this step,
    # and the linked reversal voucher when reversed.
    had_settlement_voucher: bool | None = None
    settlement_reversed: bool | None = None
    reversal_voucher_id: int | None = None
    reversal_voucher_no: str | None = None
    # What the books have not yet paid of this melding, and the voucher that
    # settled it, recognised by their amounts on 2740 (service.payments). Both
    # null on a melding that was not filed or has since been corrected; after
    # a correction, ``unpaid`` is the difference, not the whole figure.
    unpaid: Decimal | None = None
    paid_by: PaymentResponse | None = None
    documents: list[DocumentResponse]
    # Whether the ledger still says exactly what this filing says. Answered on
    # the period page, where the ledger has just been read; null elsewhere.
    # A checked melding that no longer matches cannot be sent, and the page
    # says so before the button is pressed rather than after.
    matches_ledger: bool | None = None
    # Set on a row with status ``annet_program`` or ``opphevet``.
    elsewhere: ElsewhereResponse | None = None


class ProposalResponse(BaseModel):
    """An imported settlement voucher that looks like the old program filed this term."""

    voucher_id: int
    voucher_no: str
    date: date
    description: str
    # What it moved: output VAT off 2700, input VAT off 2710, net onto 2740.
    output_vat: Decimal
    input_vat: Decimal
    amount: Decimal
    # Whether Myntos's melding for the term has exactly that output and input.
    matches: bool


class PeriodRowResponse(BaseModel):
    year: int
    termin: int
    label: str
    name: str
    start: date
    end: date
    deadline: date
    is_over: bool
    # Past the deadline with nothing filed and nothing recorded as filed
    # elsewhere.
    is_overdue: bool
    fastsatt_merverdiavgift: Decimal
    line_count: int
    status: str | None
    filed_fastsatt: Decimal | None
    changed_since_filed: bool
    # The melding last filed from Myntos, what is left to pay of it, and the
    # voucher that paid it.
    filed_id: int | None
    unpaid: Decimal | None
    paid_by: PaymentResponse | None
    filed_elsewhere: bool
    filed_elsewhere_amount: Decimal | None
    elsewhere_difference: Decimal | None
    elsewhere_proposal: ProposalResponse | None


class AccountRef(BaseModel):
    account_number: str
    name: str


class SecondNaeringResponse(BaseModel):
    """The company's second VAT return, when it files two."""

    category: str
    label: str
    period_type: str
    valid_from: date
    accounts: list[AccountRef]


class NaeringResponse(BaseModel):
    """One of the company's meldinger, for choosing which to look at."""

    category: str
    label: str
    period_type: str
    is_main: bool
    valid_from: date | None


class SettingsResponse(BaseModel):
    period_type: str
    category: str
    period_types: list[dict[str, str]]
    categories: list[dict[str, str]]
    # The second melding, or null for the ordinary company that files one.
    second: SecondNaeringResponse | None = None


class OverviewResponse(BaseModel):
    company_id: int
    year: int
    vat_registered: bool
    # Whether the financial year is closed (locked against further postings),
    # and when it was closed. Informational on historical MVA views so the UI
    # can distinguish closed historical years from live open periods.
    year_closed: bool = False
    year_closed_at: str | None = None
    # Cumulative posted balance on 2740 Oppgjørskonto mva (credit - debit;
    # positive = owed to Skatteetaten, negative = refundable, 0.00 = settled).
    settlement_account_balance: Decimal = Decimal("0.00")
    settings: SettingsResponse
    # Which melding ``periods`` are: its category.
    naering: str
    # Every melding the company files, the main one first. One for almost
    # every company; two for a farm with other business beside it.
    naeringer: list[NaeringResponse]
    periods: list[PeriodRowResponse]
    register_lookup_available: bool = False
    status_lookup_available: bool = False


class ReconciliationResponse(BaseModel):
    """The melding against the VAT accounts it should agree with.

    ``difference`` is non-zero only when something was booked to 2700 or 2710
    without a tax code, or with one on the wrong line. The register cannot do
    that; an import or a manual voucher one day might, and this is where it
    would show before it reached Skatteetaten.
    """

    output_account: Decimal
    input_account: Decimal
    difference: Decimal


class PeriodResponse(BaseModel):
    company_id: int
    year: int
    termin: int
    label: str
    name: str
    start: date
    end: date
    deadline: date
    category: str
    orgnr: str | None
    lines: list[LineResponse]
    output_vat: Decimal
    input_vat: Decimal
    fastsatt_merverdiavgift: Decimal
    reconciliation: ReconciliationResponse
    blockers: list[BlockerResponse]
    # Whether this installation can check and file at all. False when the MVA
    # app or the validation URL is not configured: the page then offers the XML
    # for upload by hand instead of a button that answers 503.
    submission_available: bool
    changed_since_filed: bool
    is_overdue: bool
    year_closed: bool = False
    year_closed_at: str | None = None
    settlement_account_balance: Decimal = Decimal("0.00")
    # A standing «Sendt fra et annet program» statement for the term, and the
    # imported voucher that looks like one when there is none yet.
    filed_elsewhere: FilingResponse | None
    elsewhere_proposal: ProposalResponse | None
    filings: list[FilingResponse]


class SettingsPayload(BaseModel):
    period_type: str | None = Field(default=None, max_length=32)
    category: str | None = Field(default=None, max_length=32)


class SecondNaeringPayload(BaseModel):
    # ``toMaaneder``, ``maaned`` or ``aar``, as Skatteetaten decided for it.
    period_type: str = Field(max_length=32)
    # The first day the second melding covers.
    valid_from: date
    # Account numbers whose VAT goes in it from that day. Replaces the list.
    accounts: list[Annotated[str, Field(max_length=32)]] = Field(max_length=500)


class ReconciliationFindingResponse(BaseModel):
    """One deterministic pre-filing MVA reconciliation or deviation finding."""

    kode: str
    alvor: Literal["advarsel", "info"]
    tittel: str
    forklaring: str
    belop: Decimal | None = None
    referanse: str | None = None


class MvaReconciliationCheckResponse(BaseModel):
    """Deterministic pre-filing MVA reconciliation and anomaly check for one term."""

    company_id: int
    year: int
    termin: int
    label: str
    naering: str
    utgaaende_konto: Decimal
    utgaaende_melding: Decimal
    inngaaende_konto: Decimal
    inngaaende_melding: Decimal
    differanse: Decimal
    oppgjorskonto_saldo: Decimal
    sammenlignet_med_terminer: int
    funn: list[ReconciliationFindingResponse]


class ValidationPayload(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    termin: int = Field(ge=1, le=12)
    # Free text sent with the melding. Skatteetaten asks for one when a figure
    # needs explaining, and the validation says so when it does.
    merknad: str | None = Field(default=None, max_length=4000)
    # Which melding, for a company that files two; the main one when left out.
    naering: str | None = Field(default=None, max_length=32)


class DirectSubmissionPayload(ValidationPayload):
    # Explicit confirmation that the person reviewed the aggregated figures and
    # wants Myntos to submit straight away when Skatteetaten reports zero findings.
    bekreftet: bool = False
    # Optional figure the person was shown before clicking submit. When provided,
    # compared exactly against the freshly built melding so a concurrent posting
    # stops the call with 409 ``melding_changed`` before validation runs.
    fastsatt_merverdiavgift: Decimal | None = None


class SubmissionPayload(BaseModel):
    # The figure the person was shown and agreed to. Compared exactly with the
    # validated one: a confirmation of a different number confirms nothing.
    fastsatt_merverdiavgift: Decimal
    bekreftet: bool


class ElsewherePayload(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    termin: int = Field(ge=1, le=12)
    # Which melding, for a company that files two; the main one when left out.
    naering: str | None = Field(default=None, max_length=32)
    # The day the other program filed it.
    filed_on: date
    # What the other program filed: positive owed, negative a refund. Optional,
    # since a person moving books over does not always have the receipt at hand.
    amount: Decimal | None = Field(default=None, max_digits=17, decimal_places=2)
    # The imported settlement voucher it was proposed from, when it was.
    voucher_id: int | None = None
    # When true (and no imported settlement voucher is linked), posts Myntos's
    # MVA settlement voucher moving 2700/2710/2711 onto 2740 Oppgjørskonto mva
    # so the VAT accounts close and a bank payment on 2740 balances.
    book_settlement: bool = False


class YearElsewherePayload(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    # Which melding, for a company that files two; the main one when left out.
    naering: str | None = Field(default=None, max_length=32)
    # When true (only allowed on an open financial year), posts Myntos's MVA
    # settlement voucher for newly marked periods that do not already carry an
    # imported SAF-T settlement voucher. Defaults to false for historical/prior
    # years whose books are already settled or imported.
    book_settlement: bool = False


class YearElsewhereResponse(BaseModel):
    company_id: int
    year: int
    naering: str
    marked_count: int
    skipped_count: int
    filings: list[FilingResponse]


class WithdrawElsewherePayload(BaseModel):
    """Optional body for taking back a «Sendt fra et annet program» statement."""

    # When true and the statement also posted a Myntos MVA settlement voucher
    # (``settlement_voucher_id``), posts a linked mirror reversal voucher in the
    # same transaction. Defaults to false so existing callers keep working
    # without altering the ledger unless explicitly asked.
    reverse_settlement: bool = False


class MvaRegisterStatusResponse(BaseModel):
    """MVA register status from Skatteetaten (``mvaregisteravgiftssubjekt``) or local fallback."""

    company_id: int
    orgnr: str | None
    kilde: Literal["skatteetaten", "lokal"]
    oppslag_status: Literal["hentet", "ikke_konfigurert", "utilgjengelig"]
    melding: str | None = None
    registered: bool
    register_status: str
    registration_date: date | None = None
    deregistration_date: date | None = None
    category: str | None = None
    categories: list[str] = Field(default_factory=list)
    period_type: str | None = None
    fetched_at: str | None = None


class MvaTermSubmissionStatusResponse(BaseModel):
    """Submission status for one MVA term."""

    year: int
    termin: int | None
    period_name: str | None
    category: str | None
    status: str
    submitted_at: str | None = None
    deadline: date | None = None
    reference: str | None = None


class MvaSubmissionStatusResponse(BaseModel):
    """Submission status across terms of one year (``mvameldinginnsendingstatus``)."""

    company_id: int
    orgnr: str | None
    year: int
    kilde: Literal["skatteetaten", "lokal"]
    oppslag_status: Literal["hentet", "ikke_konfigurert", "utilgjengelig"]
    melding: str | None = None
    terms: list[MvaTermSubmissionStatusResponse] = Field(default_factory=list)
    fetched_at: str | None = None


class MvaAltinnSyncPayload(BaseModel):
    """Request body for syncing submitted VAT periods from Altinn / Skatteetaten."""

    year: int = Field(ge=2020, le=2100)
    dry_run: bool = True
    # Which melding, for a company that files two; the main one when omitted.
    naering: str | None = Field(default=None, max_length=32)
    # When true (and dry_run is false), also post the MVA settlement voucher
    # moving 2700/2710/2711 onto 2740 for newly marked terms that have no
    # imported SAF-T settlement voucher.
    book_settlement: bool = False


class MvaAltinnSyncTermResponse(BaseModel):
    """Side-by-side status and amount comparison for one VAT period of a year."""

    year: int
    termin: int
    label: str
    start: date
    end: date
    deadline: date
    altinn_status: str | None
    altinn_filed_on: date | None
    altinn_reference: str | None
    altinn_amount: Decimal | None
    myntos_status: str | None
    ledger_amount: Decimal
    difference: Decimal | None
    agrees: bool | None
    action: Literal["allerede_i_myntos", "klar_for_merking", "ikke_levert", "ikke_utlopt"]
    marked: bool
    filing_id: int | None


class MvaAltinnSyncResponse(BaseModel):
    """Preview or result of syncing submitted MVA periods from Altinn / Skatteetaten."""

    company_id: int
    year: int
    naering: str
    dry_run: bool
    sources_used: list[str]
    notice: str | None
    ready_to_mark_count: int
    marked_count: int
    already_closed_count: int
    open_count: int
    terms: list[MvaAltinnSyncTermResponse]


class MvaXmlComparisonLineResponse(BaseModel):
    """Per-VAT-code comparison between an uploaded Altinn MVA XML and Myntos's ledger."""

    mva_kode: str
    description: str
    spesifikasjon: str | None
    imported_grunnlag: Decimal | None
    ledger_grunnlag: Decimal | None
    imported_mva: Decimal
    ledger_mva: Decimal
    difference: Decimal
    matches: bool


class MvaXmlImportResponse(BaseModel):
    """Preview or import result for an Altinn ``mvaMeldingDto`` XML file."""

    company_id: int
    dry_run: bool
    orgnr: str | None
    year: int
    termin: int
    period_type: str
    period_label: str
    category: str
    filed_on: date
    reference: str | None
    imported_fastsatt: Decimal
    ledger_fastsatt: Decimal
    difference: Decimal
    agrees: bool
    lines: list[MvaXmlComparisonLineResponse]
    already_closed: bool
    already_filed_in_myntos: bool
    already_marked_elsewhere: bool
    marked: bool
    filing_id: int | None
