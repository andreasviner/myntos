"""Period and year-end reconciliation center, auditor ZIP export, and guided tax bookings.

``GET /companies/{company_id}/avstemming``
    Run the 6 deterministic ledger reconciliation checks (bank 1920, customer
    sub-ledger 1500, supplier sub-ledger 2400, VAT 2700-2740, payroll/A-melding
    and holiday pay 5000/2600/2770/2940, and corporate tax 2500/2540 with
    optional live Skatteetaten Krav og betalinger).

``GET /companies/{company_id}/avstemming/dokumentasjon.zip``
    Download the auditor documentation ZIP archive containing the A4 PDF
    summary, 5 Norwegian Excel CSV files, and ``manifest.json`` with SHA-256
    checksums.

``POST /companies/{company_id}/avstemming/forskuddsskatt``
    Preview or post an immutable VAT-free forskuddsskatt voucher in ``BILAG``
    (``Dr 2540 / Cr 1920`` for AS; ``Dr 2060 / Cr 1920`` for ENK).

``POST /companies/{company_id}/avstemming/skatteoppgjor/forhandsvis``
    Preview every exact Debit/Credit line for a skatteoppgjør without storing
    anything.

``POST /companies/{company_id}/avstemming/skatteoppgjor``
    Preview or post an immutable VAT-free skatteoppgjør voucher in ``BILAG``.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, cast

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, Field, model_validator

from myntos.api.deps import (
    ATTACH_TO_VOUCHER,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    can_see_psd2,
    key_post,
)
from myntos.api.files import file_response
from myntos.core.error_messages_en import localize_text
from myntos.db.session import release_db_before_io
from myntos.domain.avstemming import export as avstemming_export
from myntos.domain.avstemming import service as avstemming_service
from myntos.domain.avstemming import skatt_booking
from myntos.domain.avstemming.service import CheckStatus, ReconciliationReport
from myntos.domain.avstemming.skatt_booking import SettlementDirection
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import statutory
from myntos.domain.ledger.posting import ZERO

router = APIRouter(tags=["avstemming"])

_YearQuery = Annotated[int | None, Query(ge=2000, le=2100)]
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _reject_control_values(value: Any) -> None:
    if isinstance(value, str):
        if _CTRL_CHARS_RE.search(value):
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_control_values(k)
            _reject_control_values(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_control_values(item)


class _SafeRequestModel(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_control_chars(cls, data: Any) -> Any:
        _reject_control_values(data)
        return data


# --- Reconciliation response schemas ---------------------------------------------


class DetailMetricResponse(BaseModel):
    label: str
    value: str
    amount: Decimal | None = None


class ReconciliationCheckResponse(BaseModel):
    code: str
    title: str
    status: CheckStatus
    accounts: list[str]
    gl_balance: Decimal | None
    reference_balance: Decimal | None
    difference: Decimal | None
    summary: str
    drilldown_href: str
    drilldown_label: str
    metrics: list[DetailMetricResponse]
    issues: list[str]


class ReconciliationSummaryResponse(BaseModel):
    avstemt_antall: int
    avvik_antall: int
    mangler_grunnlag_antall: int
    ikke_relevant_antall: int


class TaxBalancesResponse(BaseModel):
    as_of: date
    account_2500_provision: Decimal
    account_2540_advance_tax: Decimal
    net_payable: Decimal


class SkatteetatenSummaryResponse(BaseModel):
    tilgjengelig: bool
    status: str
    status_melding: str | None
    sum_utestaaende: Decimal
    sum_forfalt: Decimal
    sum_tilgode: Decimal
    netto_saldo: Decimal
    krav_antall: int


class Psd2AccountReconciliationResponse(BaseModel):
    connected_account_id: int
    name: str | None
    account: str | None
    currency: str
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_fetched_at: datetime | None
    last_synced_at: datetime | None
    consent_status: str


class BankPsd2SummaryResponse(BaseModel):
    psd2_connected_count: int = 0
    psd2_booked_total: Decimal | None = None
    psd2_available_total: Decimal | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_expiring_consents: int = 0
    psd2_accounts: list[Psd2AccountReconciliationResponse] = []


class ReconciliationReportResponse(BaseModel):
    company_id: int
    year: int
    as_of: date
    organisation_form: str | None
    summary: ReconciliationSummaryResponse
    checks: list[ReconciliationCheckResponse]
    bank: BankPsd2SummaryResponse
    tax_balances: TaxBalancesResponse
    skatteetaten: SkatteetatenSummaryResponse | None = None


# --- Tax booking schemas ---------------------------------------------------------


class PlannedTaxLineResponse(BaseModel):
    account_number: str
    account_description: str
    description: str
    debit: Decimal
    credit: Decimal


class ForskuddsskattRequest(_SafeRequestModel):
    income_year: int = Field(ge=2000, le=2100)
    payment_date: date
    amount: Decimal = Field(gt=Decimal("0"))
    term: int | None = Field(default=None, ge=1, le=4)
    description: str | None = Field(default=None, max_length=255)
    preview_only: bool = False


class ForskuddsskattResponse(BaseModel):
    company_id: int
    preview_only: bool
    voucher_id: int | None
    voucher_no: str | None
    journal_id: str
    voucher_type: str
    income_year: int
    payment_date: date
    amount: Decimal
    term: int | None
    organisation_form: str | None
    is_enk: bool
    description: str
    explanation: str
    lines: list[PlannedTaxLineResponse]
    total_debit: Decimal
    total_credit: Decimal
    postable: bool
    blocking_reason: str | None
    notes: list[str]


class SkatteoppgjorPreviewRequest(_SafeRequestModel):
    income_year: int = Field(ge=2000, le=2100)
    settlement_date: date
    assessed_tax: Decimal = Field(ge=Decimal("0"))
    advance_tax_paid: Decimal | None = Field(default=None, ge=Decimal("0"))
    provision_booked: Decimal | None = Field(default=None, ge=Decimal("0"))
    interest_amount: Decimal = ZERO
    settlement_direction: SettlementDirection | None = None
    book_bank_settlement: bool = False
    description: str | None = Field(default=None, max_length=255)


class SkatteoppgjorBookRequest(SkatteoppgjorPreviewRequest):
    preview_only: bool = False


class SkatteoppgjorResponse(BaseModel):
    company_id: int
    preview_only: bool
    voucher_id: int | None
    voucher_no: str | None
    journal_id: str
    voucher_type: str
    income_year: int
    settlement_date: date
    organisation_form: str | None
    is_enk: bool
    assessed_tax: Decimal
    advance_tax_paid: Decimal
    provision_booked: Decimal
    tax_correction: Decimal
    interest_amount: Decimal
    net_payable: Decimal
    settlement_direction: SettlementDirection
    book_bank_settlement: bool
    description: str
    lines: list[PlannedTaxLineResponse]
    total_debit: Decimal
    total_credit: Decimal
    postable: bool
    blocking_reason: str | None
    notes: list[str]


def _resolve_year(aar: int | None, dato: date | None) -> int:
    if aar is not None:
        return aar
    if dato is not None:
        return dato.year
    return statutory.today_in_norway().year


def _localized(code: str, text: str) -> str:
    """The tax check's sentences in the reader's language. The other checks have no English yet."""
    return localize_text(text) if code == "skatt" else text


def _report_response(report: ReconciliationReport) -> ReconciliationReportResponse:
    krav = report.tax_details.skatteetaten
    skatteetaten_resp = (
        SkatteetatenSummaryResponse(
            tilgjengelig=krav.tilgjengelig,
            status=krav.status,
            status_melding=localize_text(krav.status_melding) if krav.status_melding else None,
            sum_utestaaende=krav.sum_utestaaende,
            sum_forfalt=krav.sum_forfalt,
            sum_tilgode=krav.sum_tilgode,
            netto_saldo=krav.netto_saldo,
            krav_antall=len(krav.krav),
        )
        if krav is not None
        else None
    )
    return ReconciliationReportResponse(
        company_id=report.company_id,
        year=report.year,
        as_of=report.as_of,
        organisation_form=report.organisation_form,
        summary=ReconciliationSummaryResponse(
            avstemt_antall=report.summary.avstemt_antall,
            avvik_antall=report.summary.avvik_antall,
            mangler_grunnlag_antall=report.summary.mangler_grunnlag_antall,
            ikke_relevant_antall=report.summary.ikke_relevant_antall,
        ),
        checks=[
            ReconciliationCheckResponse(
                code=item.code,
                title=item.title,
                status=item.status,
                accounts=list(item.accounts),
                gl_balance=item.gl_balance,
                reference_balance=item.reference_balance,
                difference=item.difference,
                summary=_localized(item.code, item.summary),
                drilldown_href=item.drilldown_href,
                drilldown_label=item.drilldown_label,
                metrics=[
                    DetailMetricResponse(label=m.label, value=m.value, amount=m.amount)
                    for m in item.metrics
                ],
                issues=[_localized(item.code, issue) for issue in item.issues],
            )
            for item in report.checks
        ],
        tax_balances=TaxBalancesResponse(
            as_of=report.tax_balances.as_of,
            account_2500_provision=report.tax_balances.account_2500_provision,
            account_2540_advance_tax=report.tax_balances.account_2540_advance_tax,
            net_payable=report.tax_balances.net_payable,
        ),
        bank=BankPsd2SummaryResponse(
            psd2_connected_count=report.bank_details.psd2_connected_count,
            psd2_booked_total=report.bank_details.psd2_booked_total,
            psd2_available_total=report.bank_details.psd2_available_total,
            psd2_last_synced_at=report.bank_details.psd2_last_synced_at,
            psd2_expiring_consents=report.bank_details.psd2_expiring_consents,
            psd2_accounts=[
                Psd2AccountReconciliationResponse(
                    connected_account_id=acct.connected_account_id,
                    name=acct.name,
                    account=acct.account,
                    currency=acct.currency,
                    booked_balance=acct.booked_balance,
                    available_balance=acct.available_balance,
                    balance_fetched_at=acct.balance_fetched_at,
                    last_synced_at=acct.last_synced_at,
                    consent_status=acct.consent_status,
                )
                for acct in report.bank_details.psd2_accounts
            ],
        ),
        skatteetaten=skatteetaten_resp,
    )


def _tax_lines(lines: tuple[skatt_booking.PlannedTaxLine, ...]) -> list[PlannedTaxLineResponse]:
    return [
        PlannedTaxLineResponse(
            account_number=line.account_number,
            account_description=line.account_description,
            description=line.description,
            debit=line.debit,
            credit=line.credit,
        )
        for line in lines
    ]


def _forskuddsskatt_response(
    company_id: int, booking: skatt_booking.ForskuddsskattBooking
) -> ForskuddsskattResponse:
    plan = booking.plan
    return ForskuddsskattResponse(
        company_id=company_id,
        preview_only=booking.preview_only,
        voucher_id=booking.voucher_id,
        voucher_no=booking.voucher_no,
        journal_id=booking.journal_id,
        voucher_type=booking.voucher_type,
        income_year=plan.income_year,
        payment_date=plan.payment_date,
        amount=plan.amount,
        term=plan.term,
        organisation_form=plan.organisation_form,
        is_enk=plan.is_enk,
        description=plan.description,
        explanation=plan.explanation,
        lines=_tax_lines(plan.lines),
        total_debit=plan.total_debit,
        total_credit=plan.total_credit,
        postable=plan.postable,
        blocking_reason=plan.blocking_reason,
        notes=list(plan.notes),
    )


def _skatteoppgjor_response(
    company_id: int, booking: skatt_booking.SkatteoppgjorBooking
) -> SkatteoppgjorResponse:
    plan = booking.plan
    return SkatteoppgjorResponse(
        company_id=company_id,
        preview_only=booking.preview_only,
        voucher_id=booking.voucher_id,
        voucher_no=booking.voucher_no,
        journal_id=booking.journal_id,
        voucher_type=booking.voucher_type,
        income_year=plan.income_year,
        settlement_date=plan.settlement_date,
        organisation_form=plan.organisation_form,
        is_enk=plan.is_enk,
        assessed_tax=plan.assessed_tax,
        advance_tax_paid=plan.advance_tax_paid,
        provision_booked=plan.provision_booked,
        tax_correction=plan.tax_correction,
        interest_amount=plan.interest_amount,
        net_payable=plan.net_payable,
        settlement_direction=plan.settlement_direction,
        book_bank_settlement=plan.book_bank_settlement,
        description=plan.description,
        lines=_tax_lines(plan.lines),
        total_debit=plan.total_debit,
        total_credit=plan.total_credit,
        postable=plan.postable,
        blocking_reason=plan.blocking_reason,
        notes=list(plan.notes),
    )


# --- Routes ----------------------------------------------------------------------


@router.get("/companies/{company_id}/avstemming", openapi_extra=KEY_READ)
async def get_reconciliation(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    aar: _YearQuery = None,
    dato: date | None = None,
    fra_skatteetaten: bool = False,
) -> ReconciliationReportResponse:
    """Run all 6 period and year-end ledger reconciliation checks (avstemming).

    Computes deterministic, øre-exact checks as of ``dato`` (defaulting to
    ``31.12.<aar>`` for past years or today for the current year) across:

    1. **Bank (1920)** vs. the latest imported camt.053 bank statement closing
       balance plus unmatched bank lines, enriched additively with live PSD2
       bank balances, sync timestamps, and expiring-consent alerts in ``bank``
       when PSD2 bank connections are active.
    2. **Kundereskontro (1500)** vs. open customer receivables.
    3. **Leverandørreskontro (2400)** vs. open supplier payables.
    4. **Merverdiavgift (2700/2710/2711/2740)** vs. filed MVA-meldinger and
       reportable VAT-coded lines.
    5. **Lønn, skattetrekk, AGA og feriepenger (5000/2600/2770/2940)** vs. A07
       or accepted A-meldinger and cumulative payroll holiday-pay accruals
       (marked ``ikke_relevant`` when the company has no employees or payroll
       postings).
    6. **Skatt og Skatteetaten (2500/2540)** plus opt-in live claims from
       Skatteetaten's Krav og betalinger API when ``fra_skatteetaten=true`` and
       an approved Altinn systembruker is active.

    Read-only; open to every role with ``ledger:read``, including ``revisor``
    and ``viewer``. Refusals: 422 ``invalid_reconciliation_period`` when
    ``dato`` is outside ``aar``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = _resolve_year(aar, dato)
    report = await avstemming_service.build_reconciliation(
        db,
        context.company,
        year=year,
        as_of=dato,
        include_skatteetaten=fra_skatteetaten,
        include_psd2=can_see_psd2(request, context),
    )
    return _report_response(report)


@router.get(
    "/companies/{company_id}/avstemming/dokumentasjon.zip",
    response_model=None,
    openapi_extra=KEY_READ,
)
async def download_reconciliation_zip(
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    aar: _YearQuery = None,
    dato: date | None = None,
    fra_skatteetaten: bool = False,
) -> Response:
    """Download the auditor reconciliation documentation archive (avstemmingspakke, ZIP).

    Produces a self-contained ZIP file containing:
    - ``avstemming-sammendrag-{aar}.pdf`` (multi-page A4 summary report)
    - ``avstemming-oversikt.csv`` (6-area overview)
    - ``bank-avvik.csv`` (bank reconciliation and unmatched camt.053 lines)
    - ``kunder-apne.csv`` (open customer items reconciling to 1500)
    - ``leverandorer-apne.csv`` (open supplier items reconciling to 2400)
    - ``skatt-og-mva.csv`` (VAT clearing accounts, MVA terms, payroll/feriepenger,
      and tax accounts 2500/2540)
    - ``psd2-bankstatus.csv`` (included automatically when active PSD2 bank
      accounts are connected, listing balances, sync timestamps, and consent
      status per account)
    - ``manifest.json`` (metadata and SHA-256 checksums for every file)

    Read-only; open to every role with ``ledger:read``, including ``revisor``
    and ``viewer``. Refusals: 422 ``invalid_reconciliation_period`` when
    ``dato`` is outside ``aar``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = _resolve_year(aar, dato)
    report = await avstemming_service.build_reconciliation(
        db,
        context.company,
        year=year,
        as_of=dato,
        include_skatteetaten=fra_skatteetaten,
        include_psd2=can_see_psd2(request, context),
    )

    @dataclass(frozen=True)
    class _CompanyZipSnapshot:
        id: int
        name: str
        orgnr: str | None
        vat_registered: bool

    company_snap = _CompanyZipSnapshot(
        id=context.company.id,
        name=context.company.name,
        orgnr=context.company.orgnr,
        vat_registered=bool(context.company.vat_registered),
    )
    # Release the DB connection before CPU-bound PDF/CSV/ZIP assembly on a
    # worker thread using plain dataclasses only (no AsyncSession/ORM models).
    await release_db_before_io(db)
    pkg = await asyncio.to_thread(
        avstemming_export.build_reconciliation_zip, report, cast(Any, company_snap)
    )
    return file_response(
        pkg.content,
        media_type="application/zip",
        filename=pkg.filename,
        disposition="attachment",
        fallback="avstemming.zip",
    )


@router.post(
    "/companies/{company_id}/avstemming/forskuddsskatt",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre betaling av forskuddsskatt", attachments=ATTACH_TO_VOUCHER),
)
async def book_forskuddsskatt(
    payload: ForskuddsskattRequest,
    response: Response,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ForskuddsskattResponse:
    """Preview or post a VAT-free advance tax payment (forskuddsskatt) in ``BILAG``.

    For a Norwegian aksjeselskap (AS), advance corporate tax is booked to the
    balance sheet as ``Dr 2540 Forskuddsskatt / Cr 1920 Bankinnskudd``
    (``voucher_type="forskuddsskatt"``) and offset against assessed tax when
    the skatteoppgjør arrives. For an enkeltpersonforetak (ENK), personal
    advance tax is never a business expense, so it is booked as a private
    withdrawal: ``Dr 2060 Privatkonto / Cr 1920 Bankinnskudd``.

    Set ``preview_only=true`` to inspect the exact Debit/Credit lines without
    posting (answers 200). Posting (``preview_only=false``, answers 201) is
    irreversible under bokføringsloven, enforces financial-year and monthly
    period locks, and requires ``ledger:write`` and the ``post`` agent scope.

    Refusals: 403 ``permission_denied`` for read-only roles (revisor/viewer);
    409 ``closed_financial_year`` or ``period_locked`` when ``payment_date``
    falls in a closed year or locked month; 409 ``inactive_account`` if a
    required account is deactivated; 422 ``invalid_tax_booking`` for invalid
    amounts or sub-øre precision.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    booking = await skatt_booking.book_forskuddsskatt(
        db,
        company=context.company,
        income_year=payload.income_year,
        payment_date=payload.payment_date,
        amount=payload.amount,
        term=payload.term,
        description=payload.description,
        preview_only=payload.preview_only,
        created_by_user_id=user.id,
    )
    if booking.preview_only:
        response.status_code = status.HTTP_200_OK
    return _forskuddsskatt_response(context.company.id, booking)


@router.post(
    "/companies/{company_id}/avstemming/skatteoppgjor/forhandsvis",
    openapi_extra=KEY_READ,
)
async def preview_skatteoppgjor(
    payload: SkatteoppgjorPreviewRequest,
    context: CurrentCompany,
    db: DbSession,
) -> SkatteoppgjorResponse:
    """Preview the exact Debit/Credit voucher for a Norwegian skatteoppgjør.

    Stores nothing and is safe for read-only roles (``ledger:read`` and
    ``read`` agent keys). Reads current ``2500`` (prior tax provision) and
    ``2540`` (advance tax paid) balances as of ``settlement_date`` unless
    explicitly overridden, calculates the exact ``8300`` prior-year tax
    expense correction, handles tax interest (positive ``interest_amount`` =
    tax-free rentegodtgjørelse on ``8050``; negative = non-deductible
    rentetillegg on ``8150``), and shows either the remaining payable/refund on
    ``2500`` or the full bank settlement on ``1920`` when
    ``book_bank_settlement=true``.

    Always show the preview lines to the person and wait for confirmation
    before calling ``POST /api/v1/companies/{company_id}/avstemming/skatteoppgjor``.
    Refusals: 422 ``invalid_tax_booking`` on sub-øre or invalid inputs.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    plan = await skatt_booking.preview_skatteoppgjor(
        db,
        company=context.company,
        income_year=payload.income_year,
        settlement_date=payload.settlement_date,
        assessed_tax=payload.assessed_tax,
        advance_tax_paid=payload.advance_tax_paid,
        provision_booked=payload.provision_booked,
        interest_amount=payload.interest_amount,
        settlement_direction=payload.settlement_direction,
        book_bank_settlement=payload.book_bank_settlement,
        description=payload.description,
    )
    booking = skatt_booking.SkatteoppgjorBooking(plan=plan, preview_only=True)
    return _skatteoppgjor_response(context.company.id, booking)


@router.post(
    "/companies/{company_id}/avstemming/skatteoppgjor",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre skatteoppgjør", attachments=ATTACH_TO_VOUCHER),
)
async def book_skatteoppgjor(
    payload: SkatteoppgjorBookRequest,
    response: Response,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SkatteoppgjorResponse:
    """Preview or post an immutable VAT-free skatteoppgjør voucher in ``BILAG``.

    Settles a company's annual tax assessment (skatteoppgjør) for
    ``income_year`` on ``settlement_date``: clears prior ``2540`` advance tax,
    adjusts ``2500`` against ``8300`` for under- or over-accrued tax from the
    earlier year, posts tax interest on ``8050`` (rentegodtgjørelse, tax-free)
    or ``8150`` (rentetillegg, non-deductible), and leaves net restskatt or
    refund on ``2500`` (or settles directly against ``1920 Bankinnskudd`` when
    ``book_bank_settlement=true``).

    Call ``POST .../avstemming/skatteoppgjor/forhandsvis`` (or pass
    ``preview_only=true``) first so the person sees every Debit/Credit line.
    Posting is irreversible under bokføringsloven, enforces closed-year and
    monthly period locks, and requires ``ledger:write`` and the ``post`` agent
    scope.

    Refusals: 403 ``permission_denied`` for read-only roles (revisor/viewer);
    409 ``closed_financial_year`` or ``period_locked`` when ``settlement_date``
    is locked; 409 ``inactive_account`` if a required account is deactivated;
    422 ``invalid_tax_booking`` when amounts do not produce a valid settlement
    or ``settlement_direction`` disagrees with the computed net amount.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    booking = await skatt_booking.book_skatteoppgjor(
        db,
        company=context.company,
        income_year=payload.income_year,
        settlement_date=payload.settlement_date,
        assessed_tax=payload.assessed_tax,
        advance_tax_paid=payload.advance_tax_paid,
        provision_booked=payload.provision_booked,
        interest_amount=payload.interest_amount,
        settlement_direction=payload.settlement_direction,
        book_bank_settlement=payload.book_bank_settlement,
        description=payload.description,
        preview_only=payload.preview_only,
        created_by_user_id=user.id,
    )
    if booking.preview_only:
        response.status_code = status.HTTP_200_OK
    return _skatteoppgjor_response(context.company.id, booking)
