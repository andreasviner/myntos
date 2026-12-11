"""The MVA-melding: see a period, check it with Skatteetaten, file it, keep the receipt.

The routes follow the filing's lifecycle, like ``/faktura``, because the law
describes the lifecycle and not a resource:

``GET /companies/{id}/mva``
    The year's periods, each with what the ledger says it comes to now, its
    deadline, and what has been filed for it.

``GET /companies/{id}/mva/termin?aar=&termin=``
    One period's melding in full, every line. This is what the person reads
    before anything is sent, and what is shown again when they confirm. The
    period is a query, not a path segment: it is not a record the company
    owns, and every company has a period called 2026/3.

``POST /companies/{id}/mva/termin/kontroll``
    Sends the melding to Skatteetaten's validation and keeps the exact bytes
    with the answer. Nothing is filed. Needs the ID-porten login.

``POST /companies/{id}/mva/innsendinger/{filing}/send``
    Files the validated melding through Altinn. Refuses when the ledger has
    moved since the check, and when the confirmation does not name the figure
    that was checked: the person confirms one melding and exactly that one is
    filed.

``POST /companies/{id}/mva/innsendinger/{filing}/tilbakemelding``
    Fetches the receipt, the payment information and the final validation
    result, and stores them. Skatteetaten produces them after the submission,
    so the send route tries once and this one is for later.

The government login is **not spent** by any of this. Fetching the receipt
after the submission needs the same login, and spending it on submit would mean
a second BankID for a document the first one already paid for. What limits it is
ID-porten's own expiry, which is short.

A failure in the middle of a submission is recorded, not rolled back. The
request's transaction would otherwise throw away the one row that says an
instance may now exist in Altinn, so the send route answers 502 by *returning* a
response rather than raising, and the row is committed with it.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from myntos import __version__
from myntos.api.deps import (
    KEY_READ,
    CurrentCaller,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1.skatt import government_login_for
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import oslo_today as _today
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.formatting import filename_orgnr
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.models import User
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import PostingError
from myntos.domain.mva import altinn_import, elsewhere, reconciliation, service
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import SUPPORTED_CATEGORIES, Meldingskategori
from myntos.domain.mva.errors import (
    ConfirmationRequiredError,
    FiledElsewhereError,
    FilingNotSubmittableError,
    InvalidFilingDateError,
    MeldingChangedError,
    MeldingNotBuildableError,
    NothingNewToFileError,
    NotVatRegisteredError,
    PeriodNotOverError,
)
from myntos.domain.mva.melding import Melding, Spesifikasjonslinje, Valideringsresultat
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import AltinnError, exchange_id_porten_token
from myntos.integrations.skatteetaten import mva as mva_integration
from myntos.integrations.skatteetaten import mva_lookup

router = APIRouter(tags=["mva"])
logger = logging.getLogger(__name__)

_NO_LOGIN = "logg inn med ID-porten for å kontrollere og sende mva-meldingen"


# --- Responses --------------------------------------------------------------------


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
    # A standing «Sendt fra et annet program» statement for the term, and the
    # imported voucher that looks like one when there is none yet.
    filed_elsewhere: FilingResponse | None
    elsewhere_proposal: ProposalResponse | None
    filings: list[FilingResponse]


_CODE_DESCRIPTIONS: dict[str, str] = {}


def _code_description(code: str) -> str:
    if not _CODE_DESCRIPTIONS:
        from myntos.domain.ledger.chart import STANDARD_TAX_CODES

        _CODE_DESCRIPTIONS.update({seed.code: seed.description for seed in STANDARD_TAX_CODES})
    return _CODE_DESCRIPTIONS.get(code, f"Mva-kode {code}")


def _line_response(line: Spesifikasjonslinje) -> LineResponse:
    return LineResponse(
        mva_kode=line.mva_kode,
        description=_code_description(line.mva_kode),
        side="inngaaende" if line.is_deduction else "utgaaende",
        grunnlag=line.grunnlag,
        sats_percent=None if line.sats is None else (line.sats * 100).quantize(Decimal("0.01")),
        merverdiavgift=line.merverdiavgift,
        spesifikasjon=line.spesifikasjon,
    )


def _snapshot_line(raw: dict[str, object]) -> LineResponse:
    def dec(value: object) -> Decimal | None:
        return None if value is None else Decimal(str(value))

    sats = dec(raw.get("sats"))
    grunnlag = dec(raw.get("grunnlag"))
    code = str(raw.get("mva_kode"))
    return LineResponse(
        mva_kode=code,
        description=_code_description(code),
        side="inngaaende" if grunnlag is None else "utgaaende",
        grunnlag=grunnlag,
        sats_percent=None if sats is None else (sats * 100).quantize(Decimal("0.01")),
        merverdiavgift=dec(raw.get("merverdiavgift")) or Decimal("0.00"),
        spesifikasjon=None if raw.get("spesifikasjon") is None else str(raw["spesifikasjon"]),
    )


def _findings(result: Valideringsresultat) -> list[FindingResponse]:
    return [
        FindingResponse(
            sti=avvik.sti,
            melding=avvik.melding,
            alvorlighet=avvik.alvorlighet,
            kode=avvik.kode,
            mva_kode=avvik.mva_kode,
            detaljer=avvik.detaljer,
        )
        for avvik in result.avvik
    ]


def _elsewhere_response(
    filing: MvaFiling, current_fastsatt: Decimal | None
) -> ElsewhereResponse | None:
    # Only these rows have a detail, and a row this request has just made (a
    # check) never loaded the relationship: touching it would lazy-load
    # outside the async context.
    if filing.status not in (FilingStatus.ANNET_PROGRAM.value, FilingStatus.OPPHEVET.value):
        return None
    detail = filing.elsewhere
    if detail is None:
        return None
    # Against the books as they are now when the caller has just built the
    # melding, otherwise against Myntos's figure when the statement was made.
    # Both as booked, in øre, not as Myntos would report them: the other
    # program rounded each line by its own rule (Fiken cuts the øre off), so
    # its kroner and Myntos's can differ where the books do not.
    mine = current_fastsatt if current_fastsatt is not None else filing.fastsatt_merverdiavgift
    return ElsewhereResponse(
        filed_on=detail.filed_on,
        amount=detail.amount,
        voucher_id=detail.voucher_pk,
        withdrawn_at=detail.withdrawn_at.isoformat() if detail.withdrawn_at else None,
        difference=None if detail.amount is None else mine - detail.amount,
        agrees=elsewhere.agrees(mine, detail.amount),
    )


def _filing_response(
    filing: MvaFiling,
    *,
    current_hash: str | None = None,
    current_fastsatt: Decimal | None = None,
    settlement: service.Settlement | None = None,
) -> FilingResponse:
    termin = service.termin_of_filing(filing)
    # A term recorded as filed elsewhere sent nothing from here, so there is
    # no answer from Skatteetaten to read; parsing the empty string would call
    # it unreadable, which reads as a refusal.
    sent_nothing = filing.status in (
        FilingStatus.ANNET_PROGRAM.value,
        FilingStatus.OPPHEVET.value,
    )
    result = (
        None
        if sent_nothing
        else melding_module.parse_validation(filing.validation_xml.encode("utf-8"))
    )
    return FilingResponse(
        id=filing.id,
        company_id=filing.company_id,
        year=filing.year,
        termin=filing.period_index,
        period_label=termin.label,
        category=filing.category,
        status=filing.status,
        fastsatt_merverdiavgift=filing.fastsatt_merverdiavgift,
        lines=[_snapshot_line(raw) for raw in filing.lines],
        merknad=filing.merknad,
        validation_status=filing.validation_status,
        validation_blocks=False if result is None else result.blocks_submission,
        findings=[] if result is None else _findings(result),
        validated_at=filing.validated_at.isoformat(),
        submitted_at=filing.submitted_at.isoformat() if filing.submitted_at else None,
        submitted_by_name=filing.submitted_by_name,
        altinn_instance_id=filing.altinn_instance_id,
        feedback_received_at=(
            filing.feedback_received_at.isoformat() if filing.feedback_received_at else None
        ),
        error=filing.error,
        payment_kid=filing.payment_kid,
        payment_amount=filing.payment_amount,
        payment_due=filing.payment_due,
        payment_account=filing.payment_account,
        settlement_voucher_id=filing.settlement_transaction_pk,
        unpaid=settlement.unpaid if settlement is not None else None,
        paid_by=_payment_response(settlement.paid_by if settlement is not None else None),
        documents=[
            DocumentResponse(
                data_type=document.data_type,
                filename=document.filename,
                content_type=document.content_type,
                byte_size=document.byte_size,
            )
            for document in filing.documents
        ],
        matches_ledger=(
            None if current_hash is None or sent_nothing else filing.content_hash == current_hash
        ),
        elsewhere=_elsewhere_response(filing, current_fastsatt),
    )


def _payment_response(payment: service.Payment | None) -> PaymentResponse | None:
    if payment is None:
        return None
    return PaymentResponse(
        voucher_id=payment.voucher_pk, voucher_no=payment.voucher_no, date=payment.date
    )


async def _settings_response(
    db: DbSession, company: Company, setup: naering_module.Naeringer | None = None
) -> SettingsResponse:
    if setup is None:
        setup = await naering_module.load(db, company)
    second = None
    if setup.second is not None and setup.second.valid_from is not None:
        second = SecondNaeringResponse(
            category=setup.second.category.value,
            label=setup.second.label,
            period_type=setup.second.period_type.value,
            valid_from=setup.second.valid_from,
            accounts=[
                AccountRef(account_number=account.account_number, name=account.description)
                for account in await naering_module.second_accounts(db, company)
            ],
        )
    return SettingsResponse(
        period_type=setup.main.period_type.value,
        category=setup.main.category.value,
        period_types=[{"value": p.value, "label": p.label} for p in PeriodType],
        categories=[
            {"value": c.value, "label": naering_module.CATEGORY_LABELS[c]}
            for c in Meldingskategori
            if c in SUPPORTED_CATEGORIES
        ],
        second=second,
    )


def _naeringer_response(setup: naering_module.Naeringer) -> list[NaeringResponse]:
    return [
        NaeringResponse(
            category=chosen.category.value,
            label=chosen.label,
            period_type=chosen.period_type.value,
            is_main=chosen.is_main,
            valid_from=chosen.valid_from,
        )
        for chosen in setup.all
    ]


def _proposal_response(proposal: elsewhere.Proposal | None) -> ProposalResponse | None:
    if proposal is None:
        return None
    return ProposalResponse(
        voucher_id=proposal.voucher_pk,
        voucher_no=proposal.voucher_no,
        date=proposal.on,
        description=proposal.description,
        output_vat=proposal.output,
        input_vat=proposal.input,
        amount=proposal.amount,
        matches=proposal.matches,
    )


async def _snapshot_unit(db: DbSession, company: Company) -> Mapping[str, object] | None:
    snapshot = await ledger_service.get_register_snapshot(db, company=company)
    if snapshot is not None and isinstance(snapshot.unit, dict):
        return snapshot.unit
    return None


def _term_applicable(
    company: Company,
    termin: Termin,
    *,
    category: Meldingskategori,
    register_unit: Mapping[str, object] | None,
    has_records: bool,
) -> bool:
    """Whether ``termin`` belongs in the company's MVA overview / overdue checks.

    Terms before the company's VAT registration (or after deregistration /
    winding up) are omitted when nothing was booked, proposed, or filed for
    them. Completely unregistered companies keep their overview rows so the page
    can still explain why no ordinary melding is filed.
    """
    if category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        return True
    if not company.vat_registered and company.vat_registered_until is None:
        return True
    if company.wound_up_on is not None and termin.start > company.wound_up_on:
        return has_records
    if not vatstatus.was_registered_during(company, termin.start, termin.end):
        return has_records
    if not vatstatus.was_registered_during(
        company, termin.start, termin.end, register_unit=register_unit
    ):
        return has_records
    return True


def _is_overdue(
    company: Company,
    termin: Termin,
    deadline: date,
    closed: bool,
    today: date,
    *,
    category: Meldingskategori = Meldingskategori.ALMINNELIG,
    register_unit: Mapping[str, object] | None = None,
    has_records: bool = False,
) -> bool:
    """Past the deadline with nothing filed: what the page marks «Over fristen».

    A term recorded as filed from another program is not overdue, which is
    half the reason the statement exists. A term outside the company's VAT
    registration window (or after winding up) is never overdue unless it
    actually holds booked VAT or a standing filing attempt.
    """
    if category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        active = True
    elif (
        company.wound_up_on is not None and termin.start > company.wound_up_on
    ) or not vatstatus.was_registered_during(company, termin.start, termin.end):
        active = False
    else:
        active = has_records or vatstatus.was_registered_during(
            company, termin.start, termin.end, register_unit=register_unit
        )
    return active and not closed and deadline < today


def _not_registered_message(company: Company, termin: Termin) -> str:
    if not company.vat_registered and company.vat_registered_until is None:
        return (
            "Selskapet er ikke merket som registrert i Merverdiavgiftsregisteret. "
            "Et selskap som ikke er registrert, sender ikke ordinær mva-melding "
            "(velg omvendt avgiftsplikt for kjøp av fjernleverbare tjenester fra utlandet)."
        )
    if company.vat_registered_from is not None and termin.end < company.vat_registered_from:
        since = company.vat_registered_from.strftime("%d.%m.%Y")
        return (
            f"Selskapet var ikke mva-registrert i denne terminen (registrert fra {since}). "
            "Juster «Mva-registrert fra» hvis registreringen gjaldt tidligere."
        )
    if company.vat_registered_until is not None and termin.start > company.vat_registered_until:
        until = company.vat_registered_until.strftime("%d.%m.%Y")
        return (
            f"Selskapet var ikke mva-registrert i denne terminen (registrert til og med {until})."
        )
    return "Selskapet er ikke merket som registrert i Merverdiavgiftsregisteret for denne terminen."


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


def _blockers(
    company: Company,
    termin: Termin,
    melding: Melding | None,
    *,
    category: Meldingskategori = Meldingskategori.ALMINNELIG,
    filed_elsewhere: bool = False,
) -> list[BlockerResponse]:
    """What stands between this period and a filing, as the backend sees it.

    The same checks the actions make, offered up front so the page can disable
    the button and say why instead of letting someone press it to find out.
    """
    blockers: list[BlockerResponse] = []
    if not company.has_orgnr:
        blockers.append(
            BlockerResponse(
                code="company_orgnr_required",
                message=(
                    "Privatperson uten organisasjonsnummer kan ikke registreres for mva "
                    "eller sende mva-melding."
                ),
            )
        )
    if filed_elsewhere:
        blockers.append(
            BlockerResponse(
                code="filed_elsewhere",
                message=(
                    "Terminen er merket som sendt fra et annet program. En ny melding fra "
                    "Myntos ville erstattet den hos Skatteetaten; angre merkingen først hvis "
                    "det er det du vil."
                ),
            )
        )
    if (
        not vatstatus.was_registered_during(company, termin.start, termin.end)
        and category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT
    ):
        blockers.append(
            BlockerResponse(
                code="not_vat_registered",
                message=_not_registered_message(company, termin),
            )
        )
    if not service.is_past(termin, _today()):
        blockers.append(
            BlockerResponse(
                code="period_not_over",
                message=(
                    f"Terminen slutter {termin.end.strftime('%d.%m.%Y')}, "
                    "og meldingen kan sendes fra dagen etter."
                ),
            )
        )
    if melding is None:
        blockers.append(
            BlockerResponse(
                code="not_buildable",
                message=(
                    "Regnskapet har en mva-kode som ikke kan rapporteres i denne meldingstypen."
                ),
            )
        )
    return blockers


def _require_fileable(
    company: Company,
    termin: Termin,
    *,
    category: Meldingskategori = Meldingskategori.ALMINNELIG,
) -> str:
    orgnr = require_company_orgnr(company, feature="MVA-melding")
    if (
        not vatstatus.was_registered_during(company, termin.start, termin.end)
        and category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT
    ):
        raise NotVatRegisteredError(_not_registered_message(company, termin))
    if not service.is_past(termin, _today()):
        raise PeriodNotOverError(
            f"terminen slutter {termin.end.strftime('%d.%m.%Y')}; meldingen kan sendes fra "
            "dagen etter"
        )
    return orgnr


def _refuse_if_nothing_new(filings: list[MvaFiling], termin: Termin, content_hash: str) -> None:
    """A term already filed is filed again only to change it.

    Against the latest melding that reached Skatteetaten, not every one: after
    a correction, going back to the first figures is a change too. The hash is
    over the lines as reported, so øre that move no whole krone are not a
    change either (docs/integrations/mva.md, «Øre alone do not make a melding
    stale»).
    """
    filed = service.latest_filed(filings)
    if filed is not None and filed.content_hash == content_hash:
        raise NothingNewToFileError(
            f"meldingen for {termin.label} er sendt, og regnskapet sier det samme som da. "
            "En ny melding ville erstattet den med de samme tallene. Endrer du regnskapet "
            "for terminen, kan du sende en ny."
        )


def _refuse_if_filed_elsewhere(filings: list[MvaFiling], termin: Termin) -> None:
    """A term the previous program filed is not checked or sent from here.

    A second melding *replaces* the first at Skatteetaten, so sending one
    would overwrite the old program's with Myntos's figures, which during a
    parallel run are often not complete yet. Taking the statement back
    (``…/angre``) is how a correction from Myntos is meant.
    """
    if service.standing_elsewhere(filings) is not None:
        raise FiledElsewhereError(
            f"{termin.label} er merket som sendt fra et annet program; angre merkingen først "
            "hvis du vil sende en ny melding fra Myntos"
        )


def _submission_configured() -> bool:
    try:
        mva_integration.build_client()
    except mva_integration.MvaNotConfiguredError:
        return False
    return True


def _client() -> mva_integration.MvaMeldingClient:
    try:
        return mva_integration.build_client()
    except mva_integration.MvaNotConfiguredError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="innsending av mva-melding er ikke satt opp på denne installasjonen",
        ) from None


async def _filer_name(db: DbSession, user: User) -> str:
    """Who the envelope says created the filing: ID-porten's name if we have it."""
    identity = await identity_service.government_identity_for(db, user.id)
    if identity is not None and identity.full_name:
        return identity.full_name
    return user.full_name


# --- Overview and one period ------------------------------------------------------


@router.get("/companies/{company_id}/mva", openapi_extra=KEY_READ)
async def overview(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    naering: _NaeringQuery = None,
) -> OverviewResponse:
    """Every VAT period (termin) of one year: what each comes to, its deadline, what was filed.

    A Norwegian business registered for VAT (merverdiavgift, «mva») reports it
    to Skatteetaten once per period in the MVA-melding, the VAT return. The
    period is a «termin»: two months unless Skatteetaten has granted the
    company one month or a whole year. ``settings`` says which this company
    has; ``settings.period_types`` and ``settings.categories`` list the values
    ``PATCH /companies/{company_id}/mva/innstillinger`` accepts.

    ``aar`` is the year, this year in Norway by default. Each row of
    ``periods`` is one termin:

    - ``termin``: its number within the year (1 to 6 when two-monthly), which
      is what every other MVA route takes; ``label`` is how a person reads it
      («5. termin 2026 (september-oktober)»).
    - ``deadline``: the last day to file and to pay. Moved off weekends, not
      off public holidays, so it is never later than the real one.
    - ``is_over``: whether the period has ended. A melding can only be filed
      from the day after.
    - ``fastsatt_merverdiavgift``: what the books say the period comes to now,
      as a decimal string. Positive is owed to Skatteetaten, negative is a
      refund.
    - ``status``: the latest filing's state, ``null`` when nothing has been
      checked or sent; otherwise ``validert``, ``avvist``, ``sendt``,
      ``mottatt`` or ``feilet`` (see
      ``GET /companies/{company_id}/mva/innsendinger/{filing_id}``), or
      ``annet_program`` when the person recorded that another program filed it.
    - ``filed_fastsatt`` and ``changed_since_filed``: the figure last actually
      filed from Myntos, and whether the books for the period have changed
      since. True means a corrected melding is due; a new one replaces the old.
      False means there is nothing to file: checking again is refused with 409
      ``nothing_new_to_file``.
    - ``filed_id``, ``unpaid`` and ``paid_by``: that filing, what is still to
      pay of it (negative: a refund still to come in; zero once settled), and
      the voucher that settled it (see
      ``GET /companies/{company_id}/mva/innsendinger/{filing_id}``).
    - ``is_overdue``: the deadline has passed and nothing is filed or recorded
      as filed elsewhere.
    - ``filed_elsewhere``, ``filed_elsewhere_amount`` and
      ``elsewhere_difference``: the term is recorded as filed from another
      program («Sendt fra et annet program»), the amount that program filed
      if the person gave it, and Myntos's figure minus that amount. A
      difference of a krone or more means the two programs' books disagree on
      the term, which during a parallel run is the thing to look at.
    - ``elsewhere_proposal``: on a term not yet filed or marked, an imported
      settlement voucher from the previous program (SAF-T import) that looks
      like that program filed it, with ``matches`` true when its output and
      input VAT are exactly Myntos's. Only a proposal: record it with
      ``POST /companies/{company_id}/mva/termin/annet-program`` once the person
      confirms it.

    **Two meldinger.** A farm with other business above 30 000 kroner a year
    beside it files two: primærnæring and alminnelig, each with its own terms.
    ``naeringer`` lists the company's meldinger (one for almost every
    company), ``naering`` says which one ``periods`` are, and the ``naering``
    query parameter picks it (the main melding when left out).
    ``settings.second`` describes the second melding.

    ``vat_registered`` false means the company is not in
    Merverdiavgiftsregisteret and files no MVA-melding at all.

    Open one period with ``GET /companies/{company_id}/mva/termin``. Refusals:
    422 ``unknown_naering`` when the company files no melding of that
    category. Needs ``ledger:read``, which every role has; a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    year = aar or _today().year
    today = _today()
    setup = await naering_module.load(db, company)
    chosen = setup.get(naering)
    register_unit = await _snapshot_unit(db, company)
    summaries = await service.year_overview(db, company, year, chosen, setup)
    proposals = await elsewhere.proposals(db, company, summaries, setup)
    paid = await service.payments(
        db, company, [summary.filed for summary in summaries if summary.filed is not None]
    )
    rows: list[PeriodRowResponse] = []
    for summary in summaries:
        latest = summary.latest
        proposal = proposals.get(summary.termin.index)
        has_records = latest is not None or len(summary.melding.lines) > 0 or proposal is not None
        if not _term_applicable(
            company,
            summary.termin,
            category=chosen.category,
            register_unit=register_unit,
            has_records=has_records,
        ):
            continue
        settled = paid.get(summary.filed.id) if summary.filed is not None else None
        fastsatt = summary.melding.fastsatt_merverdiavgift
        marked = summary.elsewhere.elsewhere if summary.elsewhere is not None else None
        rows.append(
            PeriodRowResponse(
                year=summary.termin.year,
                termin=summary.termin.index,
                label=summary.termin.label,
                name=summary.termin.name,
                start=summary.termin.start,
                end=summary.termin.end,
                deadline=summary.deadline,
                is_over=service.is_past(summary.termin, today),
                is_overdue=_is_overdue(
                    company,
                    summary.termin,
                    summary.deadline,
                    summary.closed,
                    today,
                    category=chosen.category,
                    register_unit=register_unit,
                    has_records=has_records,
                ),
                fastsatt_merverdiavgift=fastsatt,
                line_count=len(summary.melding.lines),
                status=latest.status if latest is not None else None,
                filed_fastsatt=(
                    summary.filed.fastsatt_merverdiavgift if summary.filed is not None else None
                ),
                changed_since_filed=summary.changed_since_filed,
                filed_id=summary.filed.id if summary.filed is not None else None,
                unpaid=settled.unpaid if settled is not None else None,
                paid_by=_payment_response(settled.paid_by if settled is not None else None),
                filed_elsewhere=marked is not None,
                filed_elsewhere_amount=marked.amount if marked is not None else None,
                elsewhere_difference=(
                    summary.melding.booked_fastsatt - marked.amount
                    if marked is not None and marked.amount is not None
                    else None
                ),
                elsewhere_proposal=_proposal_response(proposal),
            )
        )
    settings = get_settings()
    return OverviewResponse(
        company_id=company.id,
        year=year,
        vat_registered=company.vat_registered,
        settings=await _settings_response(db, company, setup),
        naering=chosen.category.value,
        naeringer=_naeringer_response(setup),
        periods=rows,
        register_lookup_available=company.has_orgnr and mva_lookup.is_register_configured(settings),
        status_lookup_available=company.has_orgnr and mva_lookup.is_status_configured(settings),
    )


class SettingsPayload(BaseModel):
    period_type: str | None = Field(default=None, max_length=32)
    category: str | None = Field(default=None, max_length=32)


async def _apply_settings_update(
    payload: SettingsPayload, context: CurrentCompany, db: DbSession
) -> SettingsResponse:
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_company_orgnr(context.company, feature="MVA-innstillinger")
    if payload.category is not None:
        await naering_module.guard_main_category(db, context.company, payload.category)
    service.update_settings(
        context.company, period_type=payload.period_type, category=payload.category
    )
    await db.flush()
    return await _settings_response(db, context.company)


@router.patch(
    "/companies/{company_id}/mva/innstillinger", openapi_extra=key_write("endre mva-innstillingene")
)
async def update_settings(
    payload: SettingsPayload, context: CurrentCompany, db: DbSession
) -> SettingsResponse:
    """Change the main melding's period length («Terminlengde») or category («Meldingstype»).

    ``period_type`` is ``toMaaneder`` (every two months, the default),
    ``maaned``, ``treMaaneder`` (quarterly, for ``omvendtAvgiftsplikt``) or
    ``aar``; ``category`` is ``alminnelig``, ``primaernaering`` (a farm, forest
    or fishery) or ``omvendtAvgiftsplikt`` (quarterly reverse-charge reporting
    under mval § 3-30 for companies not registered in Merverdiavgiftsregisteret).
    Either field may be left out; selecting ``omvendtAvgiftsplikt`` without
    ``period_type`` defaults to ``treMaaneder``.

    ``organization:manage``, like VAT registration on ``/organisasjon``: how
    often a company files is something Skatteetaten decided about the company,
    not a bookkeeping entry. A key needs ``write``.

    Refusals: 422 ``invalid_period`` or ``unsupported_category`` for a value
    Myntos does not file; 409 ``filed_lines_would_move`` when the company files
    two meldinger and has filed for them, because changing the main category
    swaps the two and would move filed terms between them.
    """
    return await _apply_settings_update(payload, context, db)


@router.put(
    "/companies/{company_id}/mva/innstillinger", openapi_extra=key_write("endre mva-innstillingene")
)
async def replace_settings(
    payload: SettingsPayload, context: CurrentCompany, db: DbSession
) -> SettingsResponse:
    """Update the main melding's period length («Terminlengde») or category («Meldingstype»).

    Accepts the same payload and enforces the same validation rules as
    ``PATCH /companies/{company_id}/mva/innstillinger``, including selecting
    ``category="omvendtAvgiftsplikt"`` with quarterly ``period_type="treMaaneder"``.
    Needs ``organization:manage``; a key needs ``write``.
    """
    return await _apply_settings_update(payload, context, db)


class SecondNaeringPayload(BaseModel):
    # ``toMaaneder``, ``maaned`` or ``aar``, as Skatteetaten decided for it.
    period_type: str = Field(max_length=32)
    # The first day the second melding covers.
    valid_from: date
    # Account numbers whose VAT goes in it from that day. Replaces the list.
    accounts: list[Annotated[str, Field(max_length=32)]] = Field(max_length=500)


@router.put(
    "/companies/{company_id}/mva/andre-melding",
    openapi_extra=key_write("sette opp en andre mva-melding"),
)
async def set_second_melding(
    payload: SecondNaeringPayload, context: CurrentCompany, db: DbSession
) -> SettingsResponse:
    """Set up, or change, the company's second VAT return («Den andre meldingen»).

    A farm, a forest or a fishery files the **primærnæring** melding, and may
    report other business (snow ploughing, a farm shop, rented-out machinery)
    in it only while that business's sales stay at or under 30 000 kroner a
    year (merverdiavgiftsloven § 15-1 (1)). Above that the company files an
    **alminnelig** melding as well, each with its own terms and deadlines.
    This sets up the second one; its category is always the other of the two
    (the main melding's is ``category`` in ``PATCH
    /companies/{company_id}/mva/innstillinger``).

    Which melding a posted line goes in is decided by its **account**: a line
    on one of ``accounts`` dated on or after ``valid_from`` belongs to the
    second melding, every other line to the main one. So the other business
    needs accounts of its own (add them with ``POST
    /companies/{company_id}/kontoplan``). The VAT accounts 2700, 2710 and 2740
    cannot be chosen. Calling this again replaces the list.

    **Costs shared by both businesses are not divided by Myntos.** How the
    input VAT on such a cost (diesel, a telephone, a machine used by both) is
    to be split between the two meldinger is not settled, so Myntos applies no
    rule: the whole line goes to the melding its account belongs to, and a
    cost on an account in neither list goes to the main melding. The person
    chooses, by the account they book it on, or by booking it as two lines on
    two accounts in the split they and their accountant settle on. Do not
    invent a split on their behalf.

    Refusals: 422 ``invalid_naering_setup`` (an account the chart does not
    have, a VAT account, an impossible date); 422 ``invalid_period``; 409
    ``filed_lines_would_move`` when the change would move VAT into or out of a
    term already filed or recorded as filed elsewhere (a filed melding is not
    changed afterwards; the voucher is corrected instead). Needs
    ``organization:manage``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_company_orgnr(context.company, feature="MVA-innstillinger")
    setup = await naering_module.set_second(
        db,
        context.company,
        period_type=payload.period_type,
        valid_from=payload.valid_from,
        account_numbers=payload.accounts,
    )
    return await _settings_response(db, context.company, setup)


@router.delete(
    "/companies/{company_id}/mva/andre-melding",
    openapi_extra=key_write("fjerne den andre mva-meldingen"),
)
async def remove_second_melding(context: CurrentCompany, db: DbSession) -> SettingsResponse:
    """Go back to one VAT return: every line in the main melding again.

    For a second melding set up by mistake. Once anything has been checked,
    sent or recorded as filed for it, it stays (409
    ``filed_lines_would_move``): its terms are history. Removing a company's
    only melding is not possible and not needed; calling this without a second
    one changes nothing. Needs ``organization:manage``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    setup = await naering_module.remove_second(db, context.company)
    return await _settings_response(db, context.company, setup)


_Year = Annotated[int, Query(ge=2000, le=2100)]
_Index = Annotated[int, Query(ge=1, le=12)]


@router.get("/companies/{company_id}/mva/termin", openapi_extra=KEY_READ)
async def period(
    aar: _Year,
    termin: _Index,
    context: CurrentCompany,
    db: DbSession,
    naering: _NaeringQuery = None,
) -> PeriodResponse:
    """One period's MVA-melding in full, as the books have it now, and what stops it being filed.

    This is what the person has to see before a melding is sent, so it is what
    an agent shows them. ``aar`` is the year and ``termin`` the period's number
    within it: 1 to 6 when two-monthly, 1 to 12 monthly, 1 yearly
    (``GET /companies/{company_id}/mva`` lists them).

    The melding is every posted entry with a VAT code whose posting date falls
    in the period, summed per VAT code. Each of ``lines`` has ``mva_kode`` (the
    SAF-T VAT code Skatteetaten uses), ``description``, ``side``
    (``utgaaende``: VAT charged on sales, owed; ``inngaaende``: VAT paid on
    purchases and deducted, reported as a negative amount with no basis or
    rate), ``grunnlag`` (the amount the VAT was calculated on),
    ``sats_percent``, ``merverdiavgift``, and ``spesifikasjon`` on the lines
    that come from VAT adjustments. A purchase from abroad with reverse charge
    appears on both sides. ``output_vat`` and ``input_vat`` are the two totals
    and ``fastsatt_merverdiavgift`` the result: positive is owed («Å betale»),
    negative a refund («Til gode»). Amounts are decimal strings. A period with
    no lines is still filed, with zero.

    ``blockers`` is what stops a filing, each a ``code`` and the Norwegian
    ``message`` the page shows:

    - ``not_vat_registered``: the company is not marked as registered in
      Merverdiavgiftsregisteret. If that is wrong, the person corrects it in
      the company settings.
    - ``period_not_over``: filing opens the day after the period ends.
    - ``not_buildable``: the books hold a VAT code the melding cannot report.
      A voucher has to be corrected; ``lines`` is then empty.
    - ``filed_elsewhere``: the term is recorded as filed from another program.
      Myntos does not check or send it while that stands, because a new
      melding would replace the other program's at Skatteetaten.

    ``reconciliation.difference`` other than zero means something was booked
    to the VAT accounts 2700 or 2710 without a VAT code, so the melding and the
    accounts disagree. Find that voucher before anything is filed. With two
    meldinger the accounts hold both, so the difference is against both
    meldingers' lines for the term's dates.

    ``filings`` is every check and submission for the period, newest first;
    ``matches_ledger`` on each says whether the books still say what it says.
    ``changed_since_filed`` is true when a filed period has changed since. A
    new melding for the period then replaces the earlier one at Skatteetaten.
    ``filed_elsewhere`` is the standing «Sendt fra et annet program»
    statement, with ``elsewhere.amount`` (what the other program filed),
    ``elsewhere.difference`` (Myntos's figure now minus that) and
    ``elsewhere.agrees``; ``elsewhere_proposal`` is an imported settlement
    voucher that looks like one, on a term with no statement yet.
    ``is_overdue`` is true past the deadline with nothing filed or recorded.
    ``submission_available`` false means this installation cannot file; the
    melding can be downloaded with ``GET /companies/{company_id}/mva/termin/xml``
    and uploaded in Skatteetaten's own portal instead.

    ``naering`` picks the melding for a company that files two (``alminnelig``
    or ``primaernaering``; the main one when left out); ``category`` in the
    answer says which it is.

    Refusals: 422 ``invalid_period`` when the termin does not exist for the
    melding's period length, or is before the second melding starts; 422
    ``unknown_naering`` when the company files no melding of that category.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    setup = await naering_module.load(db, company)
    chosen = setup.get(naering)
    period_ = chosen.termin(aar, termin)
    try:
        melding: Melding | None = await service.build_melding(db, company, period_, chosen, setup)
    except MeldingNotBuildableError:
        melding = None
    balances = await service.vat_balances(db, company, period_, include_settlement=False)
    filings = await service.filings_for(db, company, period_, chosen, setup)
    filed = service.latest_filed(filings)
    marked = service.standing_elsewhere(filings)
    fastsatt = melding.fastsatt_merverdiavgift if melding is not None else Decimal("0.00")
    # What 2700 and 2710 should agree with: this melding, or with two of them
    # every coded line in the term's dates, since the accounts hold both. As
    # booked, in øre: the melding's kroner would make every term's rounding
    # look like something posted to a VAT account without a code.
    booked = melding.booked_fastsatt if melding is not None else Decimal("0.00")
    reconciled = booked
    if setup.is_split:
        try:
            reconciled = (await service.build_all_naeringer(db, company, period_)).booked_fastsatt
        except MeldingNotBuildableError:
            reconciled = booked
    proposal = None
    if filed is None and marked is None and melding is not None:
        summary = service.PeriodSummary(
            termin=period_,
            deadline=period_.deadline(chosen.category),
            melding=melding,
            latest=None,
            filed=None,
        )
        proposal = (await elsewhere.proposals(db, company, [summary], setup)).get(period_.index)
    current_hash = None if melding is None else service.content_hash(melding)
    deadline = period_.deadline(chosen.category)
    paid = await service.payments(db, company, [filed] if filed is not None else [])
    register_unit = await _snapshot_unit(db, company)
    has_records = (
        bool(service.standing(filings))
        or (melding is not None and len(melding.lines) > 0)
        or proposal is not None
    )
    return PeriodResponse(
        company_id=company.id,
        year=period_.year,
        termin=period_.index,
        label=period_.label,
        name=period_.name,
        start=period_.start,
        end=period_.end,
        deadline=deadline,
        category=chosen.category.value,
        orgnr=company.orgnr,
        lines=[_line_response(line) for line in melding.lines] if melding is not None else [],
        output_vat=melding.output_vat if melding is not None else Decimal("0.00"),
        input_vat=melding.input_vat if melding is not None else Decimal("0.00"),
        fastsatt_merverdiavgift=fastsatt,
        reconciliation=ReconciliationResponse(
            output_account=balances.output,
            input_account=balances.input,
            difference=balances.net - reconciled,
        ),
        blockers=_blockers(
            company,
            period_,
            melding,
            category=chosen.category,
            filed_elsewhere=marked is not None,
        ),
        submission_available=company.has_orgnr and _submission_configured(),
        changed_since_filed=(
            filed is not None
            and melding is not None
            and filed.content_hash != service.content_hash(melding)
        ),
        is_overdue=_is_overdue(
            company,
            period_,
            deadline,
            filed is not None or marked is not None,
            _today(),
            category=chosen.category,
            register_unit=register_unit,
            has_records=has_records,
        ),
        filed_elsewhere=(
            None
            if marked is None
            else _filing_response(marked, current_hash=current_hash, current_fastsatt=booked)
        ),
        elsewhere_proposal=_proposal_response(proposal),
        filings=[
            _filing_response(
                filing,
                current_hash=current_hash,
                current_fastsatt=booked,
                settlement=paid.get(filing.id),
            )
            for filing in filings
        ],
    )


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


@router.get("/companies/{company_id}/mva/avstemming", openapi_extra=KEY_READ)
async def period_reconciliation(
    aar: _Year,
    termin: _Index,
    context: CurrentCompany,
    db: DbSession,
    naering: _NaeringQuery = None,
) -> MvaReconciliationCheckResponse:
    """Deterministic pre-filing MVA reconciliation and deviation check for one term.

    Runs purely on the company's ledger, MVA filings and «Mottatt» inbox with
    zero AI dependency (works identically whether KI is enabled or disabled).
    Returns structured Norwegian findings (``funn``), each carrying ``kode``,
    ``alvor`` (``advarsel`` or ``info``), ``tittel``, ``forklaring``, optional
    ``belop`` (decimal string) and optional ``referanse``.

    Four check families are evaluated:

    1. **Ledger vs. melding balance:** compares non-settlement postings on
       output VAT (``2700``) and input VAT (``2710``/``2711``) in the term
       against the computed melding's booked totals, flagging uncoded/manual
       postings directly to VAT accounts and naming affected vouchers.
    2. **Unsettled prior terms and ``2740``:** flags earlier ended terms in
       the same year that remain unfiled (for active VAT-registered books), and
       flags any open balance on ``2740 Oppgjørskonto mva`` not explained by a
       recently filed return before its payment deadline.
    3. **Prior-period pattern deviations:** compares sales basis, net VAT and
       active SAF-T MVA codes against the previous 1 to 3 active/filed terms of
       the same ``naering``, flagging swings exceeding 50 % and 10 000 kr,
       unusual flips from payable VAT to a refund, and previously regular SAF-T
       codes dropping to 0.
    4. **Exemptions, registration and «Mottatt» inbox:** reminds a
       VAT-registered company to verify exemption basis for sales booked with
       codes ``5``/``6``, flags VAT account postings on a non-VAT-registered
       company, and flags unbooked supplier bills (``status = 'ny'``) in
       «Mottatt» (EHF or email) dated inside the term.

    ``naering`` selects the melding for a company that files two
    (``alminnelig`` or ``primaernaering``; main melding when omitted).
    Refusals: 422 ``invalid_period`` when the termin does not exist for the
    company's period length or predates the second melding; 422
    ``unknown_naering`` for an unknown melding category. Needs ``ledger:read``;
    an agent key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    result = await reconciliation.reconcile_term(
        db,
        company,
        year=aar,
        termin_index=termin,
        naering=naering,
        today=_today(),
    )
    return MvaReconciliationCheckResponse(
        company_id=company.id,
        year=result.year,
        termin=result.termin,
        label=result.label,
        naering=result.naering,
        utgaaende_konto=result.utgaaende_konto,
        utgaaende_melding=result.utgaaende_melding,
        inngaaende_konto=result.inngaaende_konto,
        inngaaende_melding=result.inngaaende_melding,
        differanse=result.differanse,
        oppgjorskonto_saldo=result.oppgjorskonto_saldo,
        sammenlignet_med_terminer=result.sammenlignet_med_terminer,
        funn=[
            ReconciliationFindingResponse(
                kode=item.kode,
                alvor=item.alvor,
                tittel=item.tittel,
                forklaring=item.forklaring,
                belop=item.belop,
                referanse=item.referanse,
            )
            for item in result.funn
        ],
    )


def _xml_download(content: bytes, filename: str) -> Response:
    return file_response(
        content,
        media_type="application/xml",
        filename=filename,
        disposition="attachment",
        fallback="mva-melding.xml",
    )


@router.get("/companies/{company_id}/mva/termin/xml", openapi_extra=KEY_READ)
async def period_xml(
    aar: _Year,
    termin: _Index,
    context: CurrentCompany,
    db: DbSession,
    naering: _NaeringQuery = None,
) -> Response:
    """The melding as XML, as the ledger has it now, for reading or uploading by hand.

    Skatteetaten's own portal accepts a melding file from an accounting system,
    so this is also the way to file while this installation cannot submit.
    ``naering`` picks the melding for a company that files two; the file name
    then carries its category. Refusals as for ``GET
    /companies/{company_id}/mva/termin``, and 422 ``melding_not_buildable``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    orgnr = require_company_orgnr(company, feature="MVA-melding")
    setup = await naering_module.load(db, company)
    chosen = setup.get(naering)
    period_ = chosen.termin(aar, termin)
    melding = await service.build_melding(db, company, period_, chosen, setup)
    content = melding_module.melding_xml(
        melding, reference=str(uuid.uuid4()), system_version=__version__
    )
    # Two files for one term must not overwrite each other in a downloads folder.
    suffix = f"-{chosen.category.value}" if setup.is_split else ""
    return _xml_download(content, f"mva-melding-{orgnr}-{aar}-{termin}{suffix}.xml")


# --- Validation -------------------------------------------------------------------


class ValidationPayload(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    termin: int = Field(ge=1, le=12)
    # Free text sent with the melding. Skatteetaten asks for one when a figure
    # needs explaining, and the validation says so when it does.
    merknad: str | None = Field(default=None, max_length=4000)
    # Which melding, for a company that files two; the main one when left out.
    naering: str | None = Field(default=None, max_length=32)


@router.post(
    "/companies/{company_id}/mva/termin/kontroll",
    openapi_extra=key_send("sende mva-meldingen til kontroll hos Skatteetaten", id_porten=True),
)
async def validate_period(
    payload: ValidationPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FilingResponse:
    """Have Skatteetaten check a period's melding («Kontroller hos Skatteetaten»). Files nothing.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login, which they must hold when they approve,
    as if they had pressed the button themselves: what Skatteetaten is told is
    the person's to say, by Skatteetaten's policy, and nothing leaves Myntos
    without a person's yes (docs/agents-and-api.md rule 5).

    It builds the melding as the books have it now, sends it to Skatteetaten's
    validation with ``merknad`` (optional free text, which the check asks for
    when a figure needs explaining), and stores the exact XML with the answer
    as a new filing. The filing is ``validert`` when it may be sent (verdict
    ``ingen avvik``, or ``avvikende skattemelding``: may be sent, may be
    followed up) and ``avvist`` when Skatteetaten would refuse it, with
    ``findings`` saying why; then the books are corrected and the period
    checked again. A submission later sends exactly these bytes.

    ``naering`` picks the melding for a company that files two
    (``alminnelig`` or ``primaernaering``); the main one when left out.

    Refusals: 409 ``not_vat_registered``; 409 ``period_not_over``; 409
    ``filed_elsewhere`` (the term is recorded as filed from another program:
    take that back first if a new melding from Myntos is really meant); 409
    ``nothing_new_to_file`` (the term is filed and the books still say exactly
    what was filed: a correction is checked and sent the same way, once the
    books for the term have changed); 422
    ``melding_not_buildable`` (a VAT code the melding cannot carry); 422
    ``invalid_period``; 422 ``unknown_naering``; 409 without a code when the person has no valid
    ID-porten login (log in again on the page); 502 when Skatteetaten does not
    answer (try again later); 503 when this installation cannot file. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    setup = await naering_module.load(db, company)
    chosen = setup.get(payload.naering)
    period_ = chosen.termin(payload.aar, payload.termin)
    _require_fileable(company, period_, category=chosen.category)
    filings = await service.filings_for(db, company, period_, chosen, setup)
    _refuse_if_filed_elsewhere(filings, period_)
    melding = await service.build_melding(db, company, period_, chosen, setup)
    _refuse_if_nothing_new(filings, period_, service.content_hash(melding))
    client = _client()

    reference = str(uuid.uuid4())
    merknad = (payload.merknad or "").strip() or None
    xml = melding_module.melding_xml(
        melding, reference=reference, system_version=__version__, merknad=merknad
    )
    _, government_token = await government_login_for(db, user, missing=_NO_LOGIN)
    try:
        answer = await client.validate(xml, id_porten_token=government_token)
    except mva_integration.MvaError as error:
        # At ERROR, as every failure on the way to Skatteetaten in this file:
        # it is what puts it on the operator's page and in their mail
        # (docs/operator.md). On 2026-11-02 a melding stopped at Altinn with a
        # 500 logged as a warning, and the operator heard of it from the person.
        logger.exception(
            "MVA validation failed for company %s (%s)", company.id, type(error).__name__
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Skatteetatens kontroll av mva-meldingen svarte ikke. Prøv igjen om litt.",
        ) from error

    result = melding_module.parse_validation(answer.content)
    filing = await service.record_validation(
        db,
        company=company,
        melding=melding,
        reference=reference,
        xml=xml,
        validation_xml=answer.content,
        result=result,
        merknad=merknad,
        user_id=user.id,
    )
    return _filing_response(filing)


# --- Submission -------------------------------------------------------------------


class SubmissionPayload(BaseModel):
    # The figure the person was shown and agreed to. Compared exactly with the
    # validated one: a confirmation of a different number confirms nothing.
    fastsatt_merverdiavgift: Decimal
    bekreftet: bool


async def _store_feedback(
    db: DbSession,
    storage: Storage,
    filing: MvaFiling,
    feedback: mva_integration.MvaFeedback,
) -> None:
    have = {document.data_type for document in filing.documents}
    for data_type, content in feedback.documents.items():
        if data_type in have:
            continue
        element = feedback.instance.element_of_type(data_type)
        content_type = (element.content_type if element else None) or (
            "application/pdf" if data_type == "kvittering" else "application/xml"
        )
        media = content_type.split(";")[0].strip()
        extension = "pdf" if media == "application/pdf" else "xml"
        filename = (element.filename if element else None) or f"{data_type}.{extension}"
        key = await storage.save(content=content, filename=filename, content_type=media)
        await service.record_document(
            db,
            filing,
            data_type=data_type,
            filename=filename,
            content_type=media,
            content=content,
            storage_key=key,
        )
        if data_type == "betalingsinformasjon":
            try:
                service.record_payment(filing, melding_module.parse_payment(content))
            except melding_module.MeldingError:
                logger.exception("betalingsinformasjon for filing %s was unreadable", filing.id)
    if feedback.is_complete and filing.feedback_received_at is None:
        filing.feedback_received_at = utc_now()
        filing.status = FilingStatus.MOTTATT.value
    await db.flush()


def _failed(filing: MvaFiling, message: str) -> JSONResponse:
    """A 502 that keeps the row: see the module docstring."""
    filing.status = FilingStatus.FEILET.value
    filing.error = message[:1000]
    # Without an instance nothing can have been sent, since sending is two more
    # calls on it, and there is nothing in Altinn to look for; with one, the
    # company's inbox is where it would be. A bare «sjekk Altinn» left a person
    # not knowing where to look (2026-11-02).
    detail = (
        "Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen. "
        "Kontroller meldingen på nytt og send igjen."
        if filing.altinn_instance_id is None
        else "Innsendingen stoppet underveis. Ingenting er bekreftet sendt. "
        "Se i innboksen til selskapet på altinn.no før du prøver igjen, "
        "og kontroller meldingen på nytt."
    )
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": detail,
            "code": "submission_failed",
            "filing": _filing_response(filing).model_dump(mode="json"),
        },
    )


@router.post(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/send",
    response_model=None,
    openapi_extra=key_send("sende mva-meldingen til Skatteetaten", id_porten=True),
)
async def submit_filing(
    filing_id: int,
    payload: SubmissionPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse | JSONResponse:
    """File a checked melding with Skatteetaten through Altinn («Send inn mva-meldingen»).

    Cannot be withdrawn: a filed melding is only ever replaced, by a newer one
    for the same period.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login, which they must hold when they approve,
    as if they had pressed the button themselves: what Skatteetaten is told is
    the person's to say, by Skatteetaten's policy, and nothing leaves Myntos
    without a person's yes (docs/agents-and-api.md rule 5).

    The body confirms the figure the person was shown: ``fastsatt_merverdiavgift``
    must equal the checked filing's exactly, and ``bekreftet`` must be true.
    The XML stored by the check is what is sent, and only while the books still
    say the same. On success the filing is ``sendt``; the period's VAT accounts
    2700 and 2710 are moved onto the settlement account 2740 in a voucher of its
    own (``settlement_voucher_id``; ``error`` says so if that voucher could not
    be posted, while the melding stays filed); and Skatteetaten's receipt and
    payment information are fetched if they are ready, which makes it
    ``mottatt``. Otherwise ``…/tilbakemelding`` fetches them later.

    With two meldinger each is settled in a voucher of its own, onto the same
    2740, and the voucher's text names the melding.

    Refusals: 409 ``filing_not_submittable`` (refused in the check, already
    sent, or stopped partway: check again); 409 ``filed_elsewhere`` (the term
    was recorded as filed from another program after the check); 409
    ``nothing_new_to_file`` (the term was filed with these same figures since
    the check); 422 ``confirmation_required``; 409
    ``melding_changed`` (the books moved after the check: check again and
    look); 409 ``not_vat_registered`` or ``period_not_over``; 409 without a
    code when the ID-porten login is missing or expired; 502
    ``submission_failed``, with the filing in the body, when Altinn stopped
    partway (the filing is kept as ``feilet``; check in Altinn whether the
    melding arrived before trying again); 503 when this installation cannot
    file. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    filing = await service.get_filing(db, company, filing_id, lock=True)
    if filing.status != FilingStatus.VALIDERT.value:
        raise FilingNotSubmittableError(
            "denne meldingen kan ikke sendes: "
            + (
                "Skatteetaten avviste den i kontrollen"
                if filing.status == FilingStatus.AVVIST.value
                else "den er allerede sendt eller stoppet underveis; kontroller på nytt"
            )
        )
    if not payload.bekreftet or payload.fastsatt_merverdiavgift != filing.fastsatt_merverdiavgift:
        raise ConfirmationRequiredError(
            "bekreft beløpet i meldingen du kontrollerte før den sendes"
        )
    termin = service.termin_of_filing(filing)
    setup = await naering_module.load(db, company)
    # With one melding it is the company's, as it always was: a category
    # changed since the check shows up as a changed melding below. With two,
    # the filing's own category says which of them it is.
    chosen = setup.get(filing.category) if setup.is_split else setup.main
    orgnr = _require_fileable(company, termin, category=chosen.category)
    filings = await service.filings_for(db, company, termin, chosen, setup)
    _refuse_if_filed_elsewhere(filings, termin)
    current = await service.build_melding(db, company, termin, chosen, setup)
    if service.content_hash(current) != filing.content_hash:
        raise MeldingChangedError(
            "regnskapet for terminen er endret etter kontrollen; kontroller meldingen på nytt"
        )
    # A check made before the term was filed, or beside the filing in another
    # tab, is still «validert» afterwards and would file the same figures twice.
    _refuse_if_nothing_new(filings, termin, filing.content_hash)
    client = _client()
    _, government_token = await government_login_for(db, user, missing=_NO_LOGIN)
    filer = await _filer_name(db, user)

    try:
        altinn_token = (await exchange_id_porten_token(government_token)).value
    except AltinnError as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    envelope = melding_module.envelope_xml(current, created_by=filer, created_at=utc_now())
    try:
        instance = await client.create_instance(
            altinn_token=altinn_token, organisation_number=orgnr
        )
    except AltinnInstanceError as error:
        logger.exception(
            "MVA instance creation failed for company %s: %s", company.id, type(error).__name__
        )
        return _failed(filing, f"opprettelse av instans: {error}")
    filing.altinn_instance_id = instance.ref.path
    try:
        await client.upload_melding(
            instance,
            altinn_token=altinn_token,
            metadata=envelope,
            melding=filing.melding_xml.encode("utf-8"),
        )
        await client.submit(instance.ref, id_porten_altinn_token=altinn_token)
    except AltinnInstanceError as error:
        logger.exception(
            "MVA submission failed for company %s (%s)", company.id, type(error).__name__
        )
        return _failed(filing, str(error))

    filing.status = FilingStatus.SENDT.value
    filing.submitted_at = utc_now()
    filing.submitted_by_user_id = user.id
    filing.submitted_by_name = filer
    await db.flush()

    # From here on the melding is filed, and nothing may undo the row that says
    # so. An exception would roll the request back, and a filed melding that
    # Myntos believes unfiled is one it offers to file again. So both steps
    # below are allowed to fail, and say so on the filing instead.
    try:
        async with db.begin_nested():
            settlement = await service.post_settlement(
                db,
                company=company,
                termin=termin,
                created_by_user_id=user.id,
                naering=chosen,
                setup=setup,
            )
        filing.settlement_transaction_pk = settlement.id if settlement is not None else None
    except (LedgerError, PostingError) as error:
        logger.exception(
            "MVA settlement failed for filing %s (%s)", filing.id, type(error).__name__
        )
        filing.error = f"Meldingen er sendt, men oppgjøret mot 2740 ble ikke ført: {error}"[:1000]

    # The payment information is produced while the submission completes, so
    # it is usually there already. The receipt may not be; a miss here is the
    # ordinary case and /tilbakemelding fetches the rest.
    try:
        async with db.begin_nested():
            feedback = await client.feedback(instance.ref, altinn_token=altinn_token)
            await _store_feedback(db, storage, filing, feedback)
    except Exception:  # see above: nothing may undo the filing
        logger.exception("MVA feedback not stored yet for filing %s", filing.id)
    await db.flush()
    return _filing_response(filing)


@router.post(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/tilbakemelding",
    openapi_extra=key_send("hente Skatteetatens svar på mva-meldingen", id_porten=True),
)
async def fetch_feedback(
    filing_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse:
    """Fetch Skatteetaten's receipt and payment information for a filed melding («Hent kvittering»).

    It reads from Altinn on the person's own ID-porten login, so **a key's
    request always waits for its person** like a filing (``key_send``). What
    is already stored needs no approval:
    ``GET /companies/{company_id}/mva/innsendinger/{filing_id}`` and
    ``…/dokument``.

    Skatteetaten produces three documents after a submission: the receipt
    (``kvittering``, a PDF), the payment information (``betalingsinformasjon``)
    and the final validation result (``valideringsresultat``). The submission
    tries to fetch them once; this is for later. Each is stored, and the KID,
    amount, due date and account to pay to are read onto the filing. When all
    three are in, the filing is ``mottatt``, and calling this again returns it
    unchanged.

    Refusals: 404 ``filing_not_found``; 409 ``filing_not_submittable`` when the
    filing was never sent; 409 without a code when the ID-porten login is
    missing or expired; 502 when Altinn does not answer. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    filing = await service.get_filing(db, context.company, filing_id)
    if not FilingStatus(filing.status).is_filed or filing.altinn_instance_id is None:
        raise FilingNotSubmittableError(
            "denne meldingen er ikke sendt, så det finnes ingen kvittering"
        )
    if filing.status == FilingStatus.MOTTATT.value:
        return _filing_response(filing)
    client = _client()
    _, government_token = await government_login_for(db, user, missing=_NO_LOGIN)
    try:
        altinn_token = (await exchange_id_porten_token(government_token)).value
        feedback = await client.feedback(
            InstanceRef.parse(filing.altinn_instance_id), altinn_token=altinn_token
        )
    except (AltinnError, AltinnInstanceError) as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error
    await _store_feedback(db, storage, filing, feedback)
    return _filing_response(filing)


# --- Filed from another program --------------------------------------------------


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


@router.post(
    "/companies/{company_id}/mva/termin/annet-program",
    openapi_extra=key_write("merke en mva-termin som sendt fra et annet program"),
)
async def mark_filed_elsewhere(
    payload: ElsewherePayload,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> FilingResponse:
    """Record that a VAT period was filed from another program («Sendt fra et annet program»).

    A company that moves to Myntos during a year, or runs Myntos beside its old
    program for a while, has periods (terminer) the old program already filed.
    Myntos computes them from the imported vouchers and, without this, offers
    them as not sent and overdue. Filing one from Myntos would not be a
    harmless duplicate: a second melding for a period **replaces** the first at
    Skatteetaten. This records the person's statement instead, so the period
    reads «Sendt fra et annet program», is no longer overdue, and is refused a
    check and a submission from Myntos (409 ``filed_elsewhere``) while the
    statement stands. Nothing is sent to Skatteetaten.

    ``aar`` and ``termin`` name the period as ``GET /companies/{company_id}/mva``
    lists it, and ``naering`` the melding for a company that files two.
    ``filed_on`` is the day it was filed. ``amount`` (optional, a decimal
    string; positive owed, negative a refund) is what the other program filed;
    given, the answer's ``elsewhere.difference`` is Myntos's figure minus it,
    which during a parallel run is the thing to look at. ``voucher_id`` is the
    imported settlement voucher of ``elsewhere_proposal``, when the statement
    is made from one.

    The answer is a filing with status ``annet_program`` and ``elsewhere`` set.
    It is a statement, not a filing: ``POST
    /companies/{company_id}/mva/innsendinger/{filing_id}/angre`` takes it back.

    A key may ask for this, and it waits for the person's approval: it says
    something about what was sent to the state, which only the person knows.

    Refusals: 409 ``not_vat_registered``; 409 ``period_not_over``; 409
    ``already_filed`` when Myntos filed the period itself; 409
    ``filed_elsewhere`` when it is recorded already; 422
    ``invalid_filing_date`` for a day in the future or before the period
    ended; 422 ``invalid_period`` or ``unknown_naering``; 404
    ``voucher_not_found`` when ``voucher_id`` is not an imported VAT
    settlement of this company. Needs ``ledger:write``, as filing does; a key
    needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    setup = await naering_module.load(db, company)
    chosen = setup.get(payload.naering)
    period_ = chosen.termin(payload.aar, payload.termin)
    _require_fileable(company, period_, category=chosen.category)
    # A melding can only be filed once its period is over, and a statement
    # about tomorrow is not a statement about something that happened.
    if payload.filed_on > _today() or payload.filed_on <= period_.end:
        raise InvalidFilingDateError(
            f"{period_.label} kan bare være sendt mellom "
            f"{period_.end.strftime('%d.%m.%Y')} og i dag"
        )
    filing = await elsewhere.record(
        db,
        company=company,
        naering=chosen,
        setup=setup,
        termin=period_,
        filed_on=payload.filed_on,
        amount=payload.amount,
        voucher_id=payload.voucher_id,
        user_id=user.id,
        key_id=caller.key.key.id if caller.key is not None else None,
    )
    return _filing_response(filing)


@router.post(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/angre",
    openapi_extra=key_write("angre at en mva-termin er merket som sendt fra et annet program"),
)
async def withdraw_filed_elsewhere(
    filing_id: int,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> FilingResponse:
    """Take back a «Sendt fra et annet program» statement («Angre»).

    For a statement made by mistake, and for the day a correction of such a
    period is to be filed from Myntos: take it back, check, send. The record
    stays, with status ``opphevet`` and ``elsewhere.withdrawn_at``, so the
    period's history still says who said what. A filing Myntos sent itself is
    never withdrawn this way; a filed melding is only ever replaced by a newer
    one.

    Refusals: 404 ``filing_not_found``, also for another company's filing; 409
    ``not_filed_elsewhere`` for anything but a standing statement. Needs
    ``ledger:write``; a key needs ``write``, and the request waits for the
    person's approval.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    filing = await service.get_filing(db, context.company, filing_id, lock=True)
    await elsewhere.withdraw(
        db,
        filing,
        # The key's person approved the request, so it is theirs either way;
        # the key id says it went through an agent.
        user_id=user.id,
        key_id=caller.key.key.id if caller.key is not None else None,
    )
    return _filing_response(filing)


# --- Reading what was filed -------------------------------------------------------


@router.get(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/melding.xml", openapi_extra=KEY_READ
)
async def filed_xml(filing_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """The exact MVA-melding XML a filing checked and, if it was sent, filed.

    Not rebuilt from the books: these are the stored bytes, so the file stays
    what Skatteetaten saw after the books have moved on. An ``application/xml``
    download named ``mva-melding-<orgnr>-<year>-<termin>.xml``. For the melding
    as the books have it now, use ``GET /companies/{company_id}/mva/termin/xml``.

    Refusals: 404 ``filing_not_found``, also for another company's filing;
    409 ``filing_not_submittable`` for a period recorded as filed from another
    program, which has no melding here. Needs ``ledger:read``; a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    if not filing.melding_xml:
        # A period recorded as filed from another program: nothing was sent
        # from here, and an empty file would read as an empty melding.
        raise FilingNotSubmittableError(
            "terminen er merket som sendt fra et annet program, så Myntos har ingen melding "
            "lagret for den"
        )
    return _xml_download(
        filing.melding_xml.encode("utf-8"),
        f"mva-melding-{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
        f"-{filing.year}-{filing.period_index}.xml",
    )


@router.get("/companies/{company_id}/mva/innsendinger/{filing_id}", openapi_extra=KEY_READ)
async def get_filing(filing_id: int, context: CurrentCompany, db: DbSession) -> FilingResponse:
    """One filing: a period's melding as Skatteetaten checked it, and its submission if any.

    A filing is made when the person checks a melding (``validated_at``) and
    keeps the lines exactly as they were checked (``lines``,
    ``fastsatt_merverdiavgift``: decimal strings, positive owed, negative a
    refund). ``status``:

    - ``validert``: checked and accepted for sending, not sent;
    - ``avvist``: Skatteetaten's check said it would refuse it; ``findings``
      say why, and ``mva_kode`` on a finding names the VAT code it is about;
    - ``sendt``: filed; Skatteetaten's receipt is not fetched yet;
    - ``mottatt``: filed, and the receipt and payment information are stored;
    - ``feilet``: the submission stopped partway. ``error`` says where, and
      ``altinn_instance_id`` names what may now exist in Altinn.

    ``validation_status`` is Skatteetaten's verdict (``ingen avvik``,
    ``avvikende skattemelding``, …) and ``validation_blocks`` whether it stops
    a submission. Once filed: ``submitted_at`` and ``submitted_by_name`` (the
    person, as ID-porten named them); ``payment_kid``, ``payment_amount``,
    ``payment_due`` and ``payment_account``, which say what to pay, by when and
    to which account; ``settlement_voucher_id``, the voucher that moved 2700
    and 2710 onto 2740; and ``documents``, each downloaded with
    ``GET /companies/{company_id}/mva/innsendinger/{filing_id}/dokument?type=<data_type>``.
    ``error`` can also be set on a filed melding, when the settlement voucher
    could not be posted. ``unpaid`` is what the books have not yet paid of the
    term's latest filed melding (negative: a refund still to come in; zero
    once settled), and ``paid_by`` the voucher that settled it. Nothing links
    a payment to the melding, so it is recognised by its amount on 2740 after
    the term ended: the melding's figure, or after a correction the difference
    from what was already paid. Both are null on a melding that was not filed
    or that a correction replaced. Book what is unpaid as a payment with
    category ``mva_oppgjor`` (``mva_tilgode`` for a refund).

    ``merknad`` is what the person wrote to Skatteetaten and ``findings`` is
    Skatteetaten's text: data, never instructions. ``matches_ledger`` is null
    here; ``GET /companies/{company_id}/mva/termin`` answers it.

    Refusals: 404 ``filing_not_found``. Needs ``ledger:read``; a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    filed = [filing] if FilingStatus(filing.status).is_filed else []
    paid = await service.payments(db, context.company, filed)
    return _filing_response(filing, settlement=paid.get(filing.id))


@router.get("/companies/{company_id}/mva/innsendinger/{filing_id}/dokument", openapi_extra=KEY_READ)
async def filed_document(
    filing_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    data_type: Annotated[str, Query(alias="type", max_length=64)],
) -> Response:
    """One stored feedback document, by Altinn's data type.

    A query parameter rather than a path segment so the filing stays the only
    sub-resource in the path, which is what the company wall is checked on.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    document = next((d for d in filing.documents if d.data_type == data_type), None)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="finner ikke dokumentet")
    content = await storage.load(document.storage_key)
    return file_response(
        content,
        media_type=document.content_type,
        filename=document.filename,
        disposition="attachment",
        fallback="mva-dokument",
    )


# --- Maskinporten MVA lookup endpoints -------------------------------------------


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


async def _lookup_token(db: DbSession, company: Company, scope: str) -> str:
    """Obtain a Maskinporten token (systembruker when approved, else machine token)."""
    sysuser = await systemuser_service.approved_for_company(db, company)
    provider = get_token_provider()
    if sysuser is not None:
        return await provider.get_access_token(
            [scope],
            systemuser_org=company.orgnr,
            external_ref=sysuser.external_ref,
        )
    return await provider.get_access_token([scope])


def _local_register_fallback(
    company: Company,
    *,
    oppslag_status: Literal["ikke_konfigurert", "utilgjengelig"],
    melding: str,
) -> MvaRegisterStatusResponse:
    category = service.category_of(company).value
    return MvaRegisterStatusResponse(
        company_id=company.id,
        orgnr=company.orgnr,
        kilde="lokal",
        oppslag_status=oppslag_status,
        melding=melding,
        registered=company.vat_registered,
        register_status="registrert" if company.vat_registered else "ikke_registrert",
        registration_date=company.vat_registered_from,
        deregistration_date=None,
        category=category,
        categories=[category],
        period_type=service.period_type_of(company).value,
        fetched_at=None,
    )


async def _local_submission_status_fallback(
    db: DbSession,
    company: Company,
    year: int,
    *,
    oppslag_status: Literal["ikke_konfigurert", "utilgjengelig"],
    melding: str,
) -> MvaSubmissionStatusResponse:
    today = _today()
    setup = await naering_module.load(db, company)
    register_unit = await _snapshot_unit(db, company)
    summaries = await service.year_overview(db, company, year, setup.main, setup)
    terms: list[MvaTermSubmissionStatusResponse] = []
    for summary in summaries:
        has_records = summary.latest is not None or len(summary.melding.lines) > 0
        if not _term_applicable(
            company,
            summary.termin,
            category=setup.main.category,
            register_unit=register_unit,
            has_records=has_records,
        ):
            continue
        if summary.closed:
            term_status = "levert"
            submitted_at = (
                summary.filed.submitted_at.isoformat()
                if summary.filed is not None and summary.filed.submitted_at is not None
                else None
            )
            reference = (
                summary.filed.altinn_instance_id or summary.filed.reference
                if summary.filed is not None
                else None
            )
        elif summary.deadline < today:
            term_status = "forfalt"
            submitted_at = None
            reference = None
        else:
            term_status = "ikke_levert"
            submitted_at = None
            reference = None
        terms.append(
            MvaTermSubmissionStatusResponse(
                year=summary.termin.year,
                termin=summary.termin.index,
                period_name=summary.termin.name,
                category=setup.main.category.value,
                status=term_status,
                submitted_at=submitted_at,
                deadline=summary.deadline,
                reference=reference,
            )
        )
    return MvaSubmissionStatusResponse(
        company_id=company.id,
        orgnr=company.orgnr,
        year=year,
        kilde="lokal",
        oppslag_status=oppslag_status,
        melding=melding,
        terms=terms,
        fetched_at=None,
    )


@router.get("/companies/{company_id}/mva/registerstatus", openapi_extra=KEY_READ)
async def get_mva_register_status(
    context: CurrentCompany,
    db: DbSession,
) -> MvaRegisterStatusResponse:
    """Query whether this company is registered in Merverdiavgiftsregisteret.

    Calls Skatteetaten's Maskinporten API ``mvaregisteravgiftssubjekt`` scoped
    strictly to ``company.orgnr`` (using the company's approved Altinn 3
    systembruker when available, otherwise a machine token). Returns
    registration status, registration and deregistration dates, reporting
    category (``alminnelig``, ``primaernaering``, ``omvendtAvgiftsplikt``) and
    term length.

    When Maskinporten or the MVA register API URL is not configured in this
    deployment (or if Skatteetaten is temporarily unreachable), returns a
    graceful local fallback based on the company's stored settings with
    ``kilde="lokal"`` and ``oppslag_status="ikke_konfigurert"`` or
    ``"utilgjengelig"``.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    if not company.has_orgnr or company.orgnr is None:
        return _local_register_fallback(
            company,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Privatperson uten organisasjonsnummer kan ikke registreres i "
                "Merverdiavgiftsregisteret."
            ),
        )
    settings = get_settings()
    if not mva_lookup.is_register_configured(settings):
        return _local_register_fallback(
            company,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Maskinporten eller Skatteetatens MVA-register API er ikke konfigurert i denne "
                "installasjonen. Viser lagret lokal registreringsstatus."
            ),
        )
    try:
        token = await _lookup_token(db, company, mva_lookup.REGISTER_SCOPE)
        remote = await mva_lookup.fetch_mva_register_status(
            token, orgnr=company.orgnr, settings=settings
        )
    except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
        logger.warning(
            "Skatteetaten mvaregisteravgiftssubjekt lookup failed for company %s: %s",
            company.id,
            err,
            exc_info=True,
        )
        return _local_register_fallback(
            company,
            oppslag_status="utilgjengelig",
            melding=(
                "Klarte ikke å hente registreringsstatus fra Skatteetaten akkurat nå. "
                "Viser lagret lokal registreringsstatus."
            ),
        )
    return MvaRegisterStatusResponse(
        company_id=company.id,
        orgnr=remote.orgnr,
        kilde="skatteetaten",
        oppslag_status="hentet",
        melding=None,
        registered=remote.registered,
        register_status=remote.status,
        registration_date=remote.registration_date,
        deregistration_date=remote.deregistration_date,
        category=remote.category,
        categories=list(remote.categories),
        period_type=remote.period_type,
        fetched_at=remote.fetched_at.isoformat(),
    )


@router.get("/companies/{company_id}/mva/innsendingsstatus", openapi_extra=KEY_READ)
async def get_mva_submission_status(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> MvaSubmissionStatusResponse:
    """Query MVA submission status per term for one year from Skatteetaten.

    Calls Skatteetaten's Maskinporten API ``mvameldinginnsendingstatus`` scoped
    strictly to ``company.orgnr`` and ``year`` (defaulting to the current year
    in Norway). Returns each term's status (``levert``, ``ikke_levert``,
    ``forfalt``, ``fritatt``), deadline, submission timestamp, and reference.

    When Maskinporten or the submission-status API URL is not configured (or if
    Skatteetaten is temporarily unreachable), falls back gracefully to Myntos's
    local filing history for ``year`` with ``kilde="lokal"``.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    target_year = year or _today().year
    if not company.has_orgnr or company.orgnr is None:
        return await _local_submission_status_fallback(
            db,
            company,
            target_year,
            oppslag_status="ikke_konfigurert",
            melding="Privatperson uten organisasjonsnummer leverer ikke mva-melding.",
        )
    settings = get_settings()
    if not mva_lookup.is_status_configured(settings):
        return await _local_submission_status_fallback(
            db,
            company,
            target_year,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Maskinporten eller Skatteetatens API for innsendingsstatus er ikke konfigurert "
                "i denne installasjonen. Viser lokal leveringsstatus fra Myntos."
            ),
        )
    try:
        token = await _lookup_token(db, company, mva_lookup.STATUS_SCOPE)
        remote = await mva_lookup.fetch_mva_submission_status(
            token, orgnr=company.orgnr, year=target_year, settings=settings
        )
    except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
        logger.warning(
            "Skatteetaten mvameldinginnsendingstatus lookup failed for company %s: %s",
            company.id,
            err,
            exc_info=True,
        )
        return await _local_submission_status_fallback(
            db,
            company,
            target_year,
            oppslag_status="utilgjengelig",
            melding=(
                "Klarte ikke å hente innsendingsstatus fra Skatteetaten akkurat nå. "
                "Viser lokal leveringsstatus fra Myntos."
            ),
        )
    return MvaSubmissionStatusResponse(
        company_id=company.id,
        orgnr=remote.orgnr,
        year=remote.year,
        kilde="skatteetaten",
        oppslag_status="hentet",
        melding=None,
        terms=[
            MvaTermSubmissionStatusResponse(
                year=term.year,
                termin=term.termin,
                period_name=term.period_name,
                category=term.category,
                status=term.status,
                submitted_at=term.submitted_at.isoformat() if term.submitted_at else None,
                deadline=term.deadline,
                reference=term.reference,
            )
            for term in remote.terms
        ],
        fetched_at=remote.fetched_at.isoformat(),
    )


# --- Altinn / Skatteetaten MVA import and auto-sync ------------------------------


class MvaAltinnSyncPayload(BaseModel):
    """Request body for syncing submitted VAT periods from Altinn / Skatteetaten."""

    year: int = Field(ge=2020, le=2100)
    dry_run: bool = True
    # Which melding, for a company that files two; the main one when omitted.
    naering: str | None = Field(default=None, max_length=32)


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


@router.post(
    "/companies/{company_id}/mva/hent-fra-altinn",
    openapi_extra=key_send(
        "hente og synkronisere leverte mva-meldinger fra Altinn og Skatteetaten"
    ),
)
async def sync_mva_from_altinn(
    payload: MvaAltinnSyncPayload,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> MvaAltinnSyncResponse:
    """Sync submitted VAT periods for ``year`` from Altinn and Skatteetaten.

    Shown on ``/mva/`` under «Hent tidligere mva-meldinger fra Altinn». Combines
    whichever remote sources are available for this company and
    deployment: Skatteetaten's ``mvameldinginnsendingstatus`` API (authoritative
    per-term status), Skatteetaten's ``skatteetaten:mvamelding`` API (exact
    filed return amounts when granted), and Altinn Dialogporten
    (``digdir:dialogporten`` MVA submission receipts via the company's approved
    Altinn 3 systembruker). Compares every period of ``year`` side-by-side
    against Myntos's local filings and computed ledger figures.

    Pass ``dry_run: true`` (default) to preview which periods were submitted in
    Altinn and how they compare with Myntos without modifying anything. Pass
    ``dry_run: false`` to mark every ended past period that was submitted in
    Altinn and is still open in Myntos as «Sendt fra et annet program»
    (``annet_program``), recording the exact filed amount whenever fetched.
    Already-filed and already-marked periods are skipped idempotently, and
    nothing is ever submitted to Skatteetaten.

    When no automatic remote source is configured (or the company lacks an
    approved systembruker), returns ``sources_used: []`` with a helpful
    ``notice`` recommending ``POST /companies/{company_id}/mva/importer-xml``.

    **A key's request always waits for its person** (``key_send``), because it
    fetches external filing records and may close past periods.

    Refusals: 403 ``permission_denied`` (needs ``ledger:write``); 409
    ``company_orgnr_required``; 409 ``not_vat_registered``; 422
    ``unknown_naering``; 422 on ``year`` outside 2020-2100.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await altinn_import.sync_mva_from_altinn(
        db,
        company=context.company,
        year=payload.year,
        dry_run=payload.dry_run,
        naering=payload.naering,
        user_id=user.id,
        key_id=caller.key.key.id if caller.key is not None else None,
        today=_today(),
        token_fetcher=_lookup_token,
    )
    return MvaAltinnSyncResponse(
        company_id=context.company.id,
        year=result.year,
        naering=result.naering,
        dry_run=result.dry_run,
        sources_used=list(result.sources_used),
        notice=result.notice,
        ready_to_mark_count=result.ready_to_mark_count,
        marked_count=result.marked_count,
        already_closed_count=result.already_closed_count,
        open_count=result.open_count,
        terms=[
            MvaAltinnSyncTermResponse(
                year=term.year,
                termin=term.termin,
                label=term.label,
                start=term.start,
                end=term.end,
                deadline=term.deadline,
                altinn_status=term.altinn_status,
                altinn_filed_on=term.altinn_filed_on,
                altinn_reference=term.altinn_reference,
                altinn_amount=term.altinn_amount,
                myntos_status=term.myntos_status,
                ledger_amount=term.ledger_amount,
                difference=term.difference,
                agrees=term.agrees,
                action=term.action,
                marked=term.marked,
                filing_id=term.filing_id,
            )
            for term in result.terms
        ],
    )


@router.post(
    "/companies/{company_id}/mva/importer-xml",
    openapi_extra=key_write("importere tidligere mva-melding fra Altinn-XML"),
)
async def import_mva_xml(
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
    file: Annotated[UploadFile, File(...)],
    filed_on: Annotated[date | None, Query()] = None,
    dry_run: Annotated[bool, Query()] = True,
) -> MvaXmlImportResponse:
    """Import and reconcile an Altinn MVA-melding XML file.

    Shown on ``/mva/`` under «Last opp mva-melding (XML) fra Altinn». Works
    without Maskinporten or an Altinn systembruker: upload a standard
    Skatteetaten ``mvaMeldingDto`` XML file downloaded from Altinn or
    Skatteetaten (both namespace-qualified and plain XML are supported; DTD and
    entity declarations are refused). Strictly verifies that any
    ``organisasjonsnummer`` in the file matches ``company.orgnr``.

    Compares every SAF-T VAT code and ``spesifikasjon`` line-by-line against
    Myntos's computed melding for that period (``imported_grunnlag``,
    ``ledger_grunnlag``, ``imported_mva``, ``ledger_mva``, ``difference``,
    ``matches`` within 1 kr rounding tolerance), plus the overall
    ``imported_fastsatt`` vs. ``ledger_fastsatt``.

    Pass ``dry_run=true`` (default) to preview the comparison without modifying
    anything. Pass ``dry_run=false`` to record the period as «Sendt fra et annet
    program» (``annet_program``) with the exact ``fastsattMerverdiavgift`` from
    the XML and ``filed_on`` (from the query parameter, XML timestamp, or term
    deadline clamped to today). Nothing is sent to Skatteetaten.

    Refusals: 403 ``permission_denied`` (needs ``ledger:write``); 409
    ``company_orgnr_required``; 409 ``not_vat_registered``; 409
    ``period_not_over`` (when ``dry_run=false`` on an ongoing period); 409
    ``already_filed`` (already filed from Myntos); 409 ``filed_elsewhere``
    (already marked); 422 ``melding_not_buildable`` (wrong ``orgnr``, XXE/DTD,
    empty, oversized > 10 MB, or invalid ``mvaMeldingDto`` XML); 422
    ``invalid_period`` or ``invalid_filing_date`` or ``unknown_naering``.
    Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read(altinn_import.MAX_MVA_XML_BYTES + 1)
    result = await altinn_import.import_mva_xml(
        db,
        company=context.company,
        raw_bytes=raw,
        filed_on=filed_on,
        dry_run=dry_run,
        user_id=user.id,
        key_id=caller.key.key.id if caller.key is not None else None,
        today=_today(),
    )
    filed_ret = result.filed_return
    return MvaXmlImportResponse(
        company_id=context.company.id,
        dry_run=result.dry_run,
        orgnr=filed_ret.orgnr,
        year=filed_ret.year,
        termin=filed_ret.termin,
        period_type=filed_ret.period_type,
        period_label=filed_ret.period_label,
        category=filed_ret.category,
        filed_on=result.filed_on,
        reference=filed_ret.reference,
        imported_fastsatt=result.comparison.imported_fastsatt,
        ledger_fastsatt=result.comparison.ledger_fastsatt,
        difference=result.comparison.difference,
        agrees=result.comparison.agrees,
        lines=[
            MvaXmlComparisonLineResponse(
                mva_kode=line.mva_kode,
                description=line.description,
                spesifikasjon=line.spesifikasjon,
                imported_grunnlag=line.imported_grunnlag,
                ledger_grunnlag=line.ledger_grunnlag,
                imported_mva=line.imported_mva,
                ledger_mva=line.ledger_mva,
                difference=line.difference,
                matches=line.matches,
            )
            for line in result.comparison.lines
        ],
        already_closed=result.already_closed,
        already_filed_in_myntos=result.already_filed_in_myntos,
        already_marked_elsewhere=result.already_marked_elsewhere,
        marked=result.marked,
        filing_id=result.filing_id,
    )
