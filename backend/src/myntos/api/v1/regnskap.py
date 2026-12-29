"""Statutory accounting reports and exports (bokføringsloven § 5).

``GET /companies/{company_id}/regnskap``
    Resultatregnskap and balanse for every financial year side by side, plus
    optional custom date range (``fra``, ``til``) and ``/pdf`` / ``/csv``
    exports.

``GET /companies/{company_id}/regnskap/saldobalanse`` (+ ``/pdf``, ``/csv``)
    Trial balance (saldobalanse) for any date range with IB, period debit and
    credit, net change, UB, and totals proving debit == credit.

``GET /companies/{company_id}/regnskap/hovedbok`` (+ ``/pdf``, ``/csv``)
    General ledger specification (kontospesifikasjon) per account for any date
    range, optionally narrowed to a single account (``konto``).

``GET /companies/{company_id}/regnskap/reskontro`` (+ ``/pdf``, ``/csv``)
    Customer or supplier specification (kunde- og leverandørspesifikasjon) as
    of a cutoff date (``per``) with open items, aging buckets, and exact
    reconciliation to the control account (1500/2400).

``GET /companies/{company_id}/regnskap/mva-spesifikasjon`` (+ ``/pdf``, ``/csv``)
    VAT report (MVA-spesifikasjon) for any date range, summarised by SAF-T VAT
    code with all underlying posted voucher lines.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from myntos.api.deps import KEY_READ, CurrentCompany, DbSession
from myntos.api.files import file_response
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import report, report_csv, report_pdf, statutory
from myntos.domain.ledger.errors import AccountNotFoundError, InvalidReportPeriodError
from myntos.domain.ledger.models import AccountType, Company, PartyType

router = APIRouter(tags=["regnskap"])

_SAFE_FILENAME_PART = re.compile(r"[^A-Za-z0-9_-]+")


def _safe_slug(value: str) -> str:
    return _SAFE_FILENAME_PART.sub("-", value.strip()).strip("-") or "konto"


def _pdf_response(content: bytes, filename: str) -> Response:
    return file_response(
        content,
        media_type="application/pdf",
        filename=filename,
        disposition="attachment",
        fallback="rapport.pdf",
    )


def _csv_response(content: bytes, filename: str) -> Response:
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename=filename,
        disposition="attachment",
        fallback="rapport.csv",
    )


# --- Resultat og balanse schemas --------------------------------------------------


class AccountFigureResponse(BaseModel):
    account_number: str
    description: str
    amount: Decimal


class ReportLineResponse(BaseModel):
    #: Stable across years and releases: «driftsinntekter», «arsresultat», ...
    key: str
    #: The bokmål the page shows: «Sum driftsinntekter», «Årsresultat».
    label: str
    #: ``gruppe`` sums accounts, which are listed; ``sum`` adds up lines above.
    kind: report.LineKind
    amount: Decimal
    accounts: list[AccountFigureResponse]


class YearFiguresResponse(BaseModel):
    year: int
    start_date: date
    end_date: date
    closed: bool
    voucher_count: int
    last_entry: date | None
    resultat: list[ReportLineResponse]
    balanse: list[ReportLineResponse]


class PeriodFiguresResponse(BaseModel):
    start_date: date
    end_date: date
    voucher_count: int
    last_entry: date | None
    resultat: list[ReportLineResponse]
    balanse: list[ReportLineResponse]


class AccountsResponse(BaseModel):
    company_id: int
    years: list[YearFiguresResponse]
    #: Populated when ``fra`` and ``til`` query parameters are supplied.
    period: PeriodFiguresResponse | None = None


def _lines(lines: list[report.Line]) -> list[ReportLineResponse]:
    return [
        ReportLineResponse(
            key=line.key,
            label=line.label,
            kind=line.kind,
            amount=line.amount,
            accounts=[
                AccountFigureResponse(
                    account_number=a.account_number, description=a.description, amount=a.amount
                )
                for a in line.accounts
            ],
        )
        for line in lines
    ]


def _check_optional_range(fra: date | None, til: date | None) -> tuple[date, date] | None:
    if fra is None and til is None:
        return None
    if fra is None or til is None:
        raise InvalidReportPeriodError("oppgi både fra-dato og til-dato for perioden")
    if fra > til:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")
    return fra, til


# --- Saldobalanse schemas ---------------------------------------------------------


class TrialBalanceRowResponse(BaseModel):
    account_number: str
    description: str
    account_type: AccountType
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    period_net: Decimal
    closing_balance: Decimal
    is_derived: bool


class TrialBalanceTotalsResponse(BaseModel):
    opening_debit: Decimal
    opening_credit: Decimal
    period_debit: Decimal
    period_credit: Decimal
    period_net: Decimal
    closing_debit: Decimal
    closing_credit: Decimal
    balanced: bool


class TrialBalanceResponse(BaseModel):
    company_id: int
    start_date: date
    end_date: date
    rows: list[TrialBalanceRowResponse]
    totals: TrialBalanceTotalsResponse
    undisposed_prior_result: Decimal


# --- Hovedbok schemas -------------------------------------------------------------


class GeneralLedgerLineResponse(BaseModel):
    transaction_date: date
    voucher_id: int
    voucher_no: str
    journal: str
    description: str
    party_name: str | None
    tax_code: str | None
    debit: Decimal
    credit: Decimal
    running_balance: Decimal


class GeneralLedgerAccountResponse(BaseModel):
    account_number: str
    description: str
    account_type: AccountType
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    lines: list[GeneralLedgerLineResponse]


class GeneralLedgerResponse(BaseModel):
    company_id: int
    start_date: date
    end_date: date
    account_filter: str | None
    accounts: list[GeneralLedgerAccountResponse]
    total_debit: Decimal
    total_credit: Decimal
    line_count: int


# --- Reskontro schemas ------------------------------------------------------------


class AgingBreakdownResponse(BaseModel):
    ikke_forfalt: Decimal
    dager_1_30: Decimal
    dager_31_60: Decimal
    dager_61_90: Decimal
    over_90: Decimal


class OpenItemResponse(BaseModel):
    reference: str
    document_date: date
    due_date: date
    days_overdue: int
    amount: Decimal
    description: str


class SubledgerPartyResponse(BaseModel):
    party_id: int
    party_number: str
    name: str
    orgnr: str | None
    balance_account: str
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    aging: AgingBreakdownResponse
    open_items: list[OpenItemResponse]


class SubledgerTotalsResponse(BaseModel):
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    aging: AgingBreakdownResponse


class SubledgerResponse(BaseModel):
    company_id: int
    party_type: PartyType
    as_of: date
    period_start: date
    control_accounts: list[str]
    parties: list[SubledgerPartyResponse]
    totals: SubledgerTotalsResponse
    control_account_balance: Decimal
    unallocated_balance: Decimal
    reconciles: bool


# --- MVA-spesifikasjon schemas ----------------------------------------------------


class VatSummaryRowResponse(BaseModel):
    standard_tax_code: str
    tax_code: str
    description: str
    side: str
    is_reportable: bool
    rate: Decimal
    vat_specification: str | None
    basis: Decimal | None
    vat_amount: Decimal
    line_count: int


class VatLineDetailResponse(BaseModel):
    gl_posting_date: date
    transaction_date: date
    voucher_id: int
    voucher_no: str
    journal: str
    account_number: str
    account_description: str
    description: str
    party_name: str | None
    tax_code: str
    standard_tax_code: str
    is_reportable: bool
    vat_specification: str | None
    rate: Decimal
    basis: Decimal
    output_vat: Decimal
    input_vat: Decimal
    net_vat: Decimal


class VatReportResponse(BaseModel):
    company_id: int
    start_date: date
    end_date: date
    summary: list[VatSummaryRowResponse]
    lines: list[VatLineDetailResponse]
    total_output_vat: Decimal
    total_input_vat: Decimal
    net_vat: Decimal


# --- 1. Resultatregnskap og balanse routes ----------------------------------------


@router.get("/companies/{company_id}/regnskap", openapi_extra=KEY_READ)
async def accounts(
    context: CurrentCompany,
    db: DbSession,
    fra: Annotated[
        date | None, Query(description="Valgfri startdato (YYYY-MM-DD) for periodevisning")
    ] = None,
    til: Annotated[
        date | None, Query(description="Valgfri sluttdato (YYYY-MM-DD) for periodevisning")
    ] = None,
) -> AccountsResponse:
    """The accounts for every year (resultatregnskap and balanse), optionally for a custom period.

    One entry in ``years`` per financial year the company has in Myntos,
    newest first, including years brought over from a previous program
    (SAF-T import) and a year with nothing in it yet. Use it to answer «hva
    var resultatet i fjor?», «hvordan går det i år mot i fjor?», «hva har vi i
    egenkapital?», or to show a person the years their books cover.

    Pass both ``fra`` and ``til`` (ISO dates) to also get ``period``, holding
    the profit and loss account (resultatregnskap) for ``[fra, til]`` and the
    balance sheet (balanse) as of ``til``. Omit both to keep ``period`` null
    and read the yearly side-by-side view alone. Passing only one of ``fra``
    or ``til``, or ``fra > til``, returns 422 ``invalid_report_period``.

    Each year has ``closed`` (avsluttet: the year-end close has been done),
    ``voucher_count`` and ``last_entry``, the date of its last voucher. A year
    whose ``last_entry`` is null has nothing posted: the figures are zero
    because the year has not been brought in or written, not because nothing
    happened.

    ``resultat`` is the profit and loss account for the period and ``balanse``
    the balance sheet at the period's end (everything posted up to and
    including it). Both are ordered lists of lines, laid out as an årsregnskap
    is: a line of kind ``gruppe`` is the accounts of one class of the standard
    chart (NS 4102) summed, with ``accounts`` behind it; a line of kind ``sum``
    adds up the lines above it and has no accounts.

    Signs are as the statement reads. In ``resultat``, income lines and cost
    lines are both positive in the ordinary case, and ``arsresultat`` is
    positive for a profit. In ``balanse``, assets (eiendeler) and equity and
    liabilities (egenkapital og gjeld) are both positive, and ``eiendeler``
    always equals ``egenkapital_og_gjeld``.

    ``udisponert_resultat`` under equity is result no year-end close has
    moved to equity yet. Amounts are decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    custom_range = _check_optional_range(fra, til)
    years = await report.every_year(db, company=context.company)
    period_resp: PeriodFiguresResponse | None = None
    if custom_range is not None:
        start_date, end_date = custom_range
        period_data = await report.for_period(
            db, company=context.company, start_date=start_date, end_date=end_date
        )
        period_resp = PeriodFiguresResponse(
            start_date=period_data.start_date,
            end_date=period_data.end_date,
            voucher_count=period_data.voucher_count,
            last_entry=period_data.last_entry,
            resultat=_lines(period_data.result_lines),
            balanse=_lines(period_data.balance_lines),
        )
    return AccountsResponse(
        company_id=context.company.id,
        years=[
            YearFiguresResponse(
                year=y.year,
                start_date=y.start_date,
                end_date=y.end_date,
                closed=y.closed,
                voucher_count=y.voucher_count,
                last_entry=y.last_entry,
                resultat=_lines(y.result_lines),
                balanse=_lines(y.balance_lines),
            )
            for y in years
        ],
        period=period_resp,
    )


@router.get("/companies/{company_id}/regnskap/pdf", openapi_extra=KEY_READ)
async def accounts_pdf(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
) -> Response:
    """Download Resultatregnskap og balanse as a printable PDF.

    When both ``fra`` and ``til`` are supplied, renders the profit and loss
    account for ``[fra, til]`` and balance sheet as of ``til``. When omitted,
    renders the yearly side-by-side statements for the company's financial
    years. Uses Norwegian number and date formatting (``1 234,56``,
    ``DD.MM.YYYY``) with company name, orgnr, period header and page numbers.

    Returns 422 ``invalid_report_period`` if only one date is provided or
    ``fra > til``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    custom_range = _check_optional_range(fra, til)
    if custom_range is not None:
        start_date, end_date = custom_range
        period_data = await report.for_period(
            db, company=context.company, start_date=start_date, end_date=end_date
        )
        content = report_pdf.render_accounts_pdf(context.company, period=period_data)
        filename = f"resultat-og-balanse-{start_date.isoformat()}-{end_date.isoformat()}.pdf"
    else:
        years = await report.every_year(db, company=context.company)
        content = report_pdf.render_accounts_pdf(context.company, years=years)
        filename = "resultat-og-balanse.pdf"
    return _pdf_response(content, filename)


@router.get("/companies/{company_id}/regnskap/csv", openapi_extra=KEY_READ)
async def accounts_csv(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
) -> Response:
    """Download Resultatregnskap og balanse as Excel-compatible Norwegian CSV.

    UTF-8 with BOM, semicolon-delimited with comma decimal separator so
    Norwegian Excel opens æ, ø, å and numeric columns cleanly. Pass ``fra``
    and ``til`` for a custom period, or omit both for the year-by-year table.

    Returns 422 ``invalid_report_period`` if only one date is provided or
    ``fra > til``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    custom_range = _check_optional_range(fra, til)
    if custom_range is not None:
        start_date, end_date = custom_range
        period_data = await report.for_period(
            db, company=context.company, start_date=start_date, end_date=end_date
        )
        content = report_csv.render_accounts_csv(context.company, period=period_data)
        filename = f"resultat-og-balanse-{start_date.isoformat()}-{end_date.isoformat()}.csv"
    else:
        years = await report.every_year(db, company=context.company)
        content = report_csv.render_accounts_csv(context.company, years=years)
        filename = "resultat-og-balanse.csv"
    return _csv_response(content, filename)


# --- 2. Saldobalanse routes -------------------------------------------------------


@router.get("/companies/{company_id}/regnskap/saldobalanse", openapi_extra=KEY_READ)
async def trial_balance(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    inkluder_null: bool = False,
) -> TrialBalanceResponse:
    """Saldobalanse (trial balance) for any date range.

    Lists every general ledger account with its opening balance (IB, balance
    before ``fra``), period debit, period credit, period net change, and
    closing balance (UB as of ``til``), plus totals proving that debits equal
    credits across IB, period movements, and UB. Use when the person asks for
    «saldobalanse», «råbalanse», or account balances for a period.

    Defaults to the company's latest financial year when ``fra`` and ``til``
    are omitted. Amounts are signed debit minus credit (positive = debit,
    negative = credit) as decimal strings. Opening balance vouchers in the
    ``IB`` journal dated on ``fra`` count in ``opening_balance`` rather than
    period movements. Profit-and-loss accounts open every year at zero; if an
    earlier financial year has not yet been closed, its undisposed result is
    shown on a derived equity row so IB and UB totals still prove
    ``debit == credit``.

    Set ``inkluder_null=true`` to also include accounts with zero balances and
    no movements. Returns 422 ``invalid_report_period`` if only one date is
    passed or ``fra > til``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date = await statutory.resolve_period(db, context.company, fra, til)
    tb = await statutory.trial_balance(
        db,
        company=context.company,
        start_date=start_date,
        end_date=end_date,
        include_zero=inkluder_null,
    )
    return TrialBalanceResponse(
        company_id=context.company.id,
        start_date=tb.start_date,
        end_date=tb.end_date,
        rows=[
            TrialBalanceRowResponse(
                account_number=r.account_number,
                description=r.description,
                account_type=r.account_type,
                opening_balance=r.opening_balance,
                period_debit=r.period_debit,
                period_credit=r.period_credit,
                period_net=r.period_net,
                closing_balance=r.closing_balance,
                is_derived=r.is_derived,
            )
            for r in tb.rows
        ],
        totals=TrialBalanceTotalsResponse(
            opening_debit=tb.totals.opening_debit,
            opening_credit=tb.totals.opening_credit,
            period_debit=tb.totals.period_debit,
            period_credit=tb.totals.period_credit,
            period_net=tb.totals.period_net,
            closing_debit=tb.totals.closing_debit,
            closing_credit=tb.totals.closing_credit,
            balanced=tb.totals.balanced,
        ),
        undisposed_prior_result=tb.undisposed_prior_result,
    )


@router.get("/companies/{company_id}/regnskap/saldobalanse/pdf", openapi_extra=KEY_READ)
async def trial_balance_pdf(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    inkluder_null: bool = False,
) -> Response:
    """Download Saldobalanse (trial balance) as an A4 landscape PDF.

    Defaults to the company's latest financial year when ``fra`` and ``til``
    are omitted. Returns 422 ``invalid_report_period`` for an invalid period.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date = await statutory.resolve_period(db, context.company, fra, til)
    tb = await statutory.trial_balance(
        db,
        company=context.company,
        start_date=start_date,
        end_date=end_date,
        include_zero=inkluder_null,
    )
    content = report_pdf.render_trial_balance_pdf(context.company, tb)
    filename = f"saldobalanse-{start_date.isoformat()}-{end_date.isoformat()}.pdf"
    return _pdf_response(content, filename)


@router.get("/companies/{company_id}/regnskap/saldobalanse/csv", openapi_extra=KEY_READ)
async def trial_balance_csv(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    inkluder_null: bool = False,
) -> Response:
    """Download Saldobalanse (trial balance) as Excel-compatible Norwegian CSV.

    UTF-8 BOM, semicolon-delimited, comma decimals. Defaults to the company's
    latest financial year when ``fra`` and ``til`` are omitted. Returns 422
    ``invalid_report_period`` for an invalid period. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date = await statutory.resolve_period(db, context.company, fra, til)
    tb = await statutory.trial_balance(
        db,
        company=context.company,
        start_date=start_date,
        end_date=end_date,
        include_zero=inkluder_null,
    )
    content = report_csv.render_trial_balance_csv(context.company, tb)
    filename = f"saldobalanse-{start_date.isoformat()}-{end_date.isoformat()}.csv"
    return _csv_response(content, filename)


# --- 3. Hovedbok routes -----------------------------------------------------------


async def _load_general_ledger(
    db: DbSession, company: Company, fra: date | None, til: date | None, konto: str | None
) -> tuple[date, date, statutory.GeneralLedger]:
    if konto is not None and "\x00" in konto:
        safe_konto = konto.replace("\x00", "").strip()
        raise AccountNotFoundError(f"kontoplanen har ingen konto {safe_konto}")
    start_date, end_date = await statutory.resolve_period(db, company, fra, til)
    gl = await statutory.general_ledger(
        db, company=company, start_date=start_date, end_date=end_date, account_number=konto
    )
    return start_date, end_date, gl


@router.get("/companies/{company_id}/regnskap/hovedbok", openapi_extra=KEY_READ)
async def general_ledger(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    konto: Annotated[str | None, Query(max_length=32)] = None,
) -> GeneralLedgerResponse:
    """Hovedbok (general ledger / kontospesifikasjon, bokføringsloven § 5 nr. 2).

    Returns every account with an opening balance or posted lines in
    ``[fra, til]`` (or only the requested ``konto``), with its opening balance,
    chronological posted voucher lines (date, voucher number, journal,
    description, counterparty, VAT code, debit, credit, running balance), and
    closing balance. Use when the person asks for «hovedbok»,
    «kontospesifikasjon», or a full account ledger export.

    Defaults to the company's latest financial year when ``fra`` and ``til``
    are omitted. Amounts are decimal strings, with running and opening/closing
    balances signed debit minus credit.

    Returns 404 ``account_not_found`` if ``konto`` is not in the company's
    chart of accounts, and 422 ``invalid_report_period`` for an invalid date
    range. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    _start_date, _end_date, gl = await _load_general_ledger(db, context.company, fra, til, konto)
    return GeneralLedgerResponse(
        company_id=context.company.id,
        start_date=gl.start_date,
        end_date=gl.end_date,
        account_filter=gl.account_filter,
        accounts=[
            GeneralLedgerAccountResponse(
                account_number=acc.account_number,
                description=acc.description,
                account_type=acc.account_type,
                opening_balance=acc.opening_balance,
                period_debit=acc.period_debit,
                period_credit=acc.period_credit,
                closing_balance=acc.closing_balance,
                lines=[
                    GeneralLedgerLineResponse(
                        transaction_date=ln.transaction_date,
                        voucher_id=ln.voucher_id,
                        voucher_no=ln.voucher_no,
                        journal=ln.journal,
                        description=ln.description,
                        party_name=ln.party_name,
                        tax_code=ln.tax_code,
                        debit=ln.debit,
                        credit=ln.credit,
                        running_balance=ln.running_balance,
                    )
                    for ln in acc.lines
                ],
            )
            for acc in gl.accounts
        ],
        total_debit=gl.total_debit,
        total_credit=gl.total_credit,
        line_count=gl.line_count,
    )


@router.get("/companies/{company_id}/regnskap/hovedbok/pdf", openapi_extra=KEY_READ)
async def general_ledger_pdf(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    konto: Annotated[str | None, Query(max_length=32)] = None,
) -> Response:
    """Download Hovedbok (general ledger specification) as an A4 landscape PDF.

    Pass optional ``konto`` to export a single account. Returns 404
    ``account_not_found`` for an unknown account and 422
    ``invalid_report_period`` for an invalid period. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date, gl = await _load_general_ledger(db, context.company, fra, til, konto)
    content = report_pdf.render_general_ledger_pdf(context.company, gl)
    suffix = f"-{_safe_slug(gl.account_filter)}" if gl.account_filter else ""
    filename = f"hovedbok{suffix}-{start_date.isoformat()}-{end_date.isoformat()}.pdf"
    return _pdf_response(content, filename)


@router.get("/companies/{company_id}/regnskap/hovedbok/csv", openapi_extra=KEY_READ)
async def general_ledger_csv(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
    konto: Annotated[str | None, Query(max_length=32)] = None,
) -> Response:
    """Download Hovedbok (general ledger specification) as Excel-compatible Norwegian CSV.

    UTF-8 BOM, semicolon-delimited, comma decimals. Pass optional ``konto`` to
    narrow to one account. Returns 404 ``account_not_found`` for an unknown
    account and 422 ``invalid_report_period`` for an invalid period. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date, gl = await _load_general_ledger(db, context.company, fra, til, konto)
    content = report_csv.render_general_ledger_csv(context.company, gl)
    suffix = f"-{_safe_slug(gl.account_filter)}" if gl.account_filter else ""
    filename = f"hovedbok{suffix}-{start_date.isoformat()}-{end_date.isoformat()}.csv"
    return _csv_response(content, filename)


# --- 4. Kunde- og leverandørspesifikasjon (Reskontro) routes ----------------------


@router.get("/companies/{company_id}/regnskap/reskontro", openapi_extra=KEY_READ)
async def subledger(
    context: CurrentCompany,
    db: DbSession,
    type: Literal["kunde", "leverandor"] = "kunde",
    per: date | None = None,
    fra: date | None = None,
    inkluder_null: bool = False,
) -> SubledgerResponse:
    """Kunde- og leverandørspesifikasjon (open items and aging, bokføringsloven § 5 nr. 3-4).

    Set ``type=kunde`` (default) for customers (kundereskontro, control account
    1500) or ``type=leverandor`` for suppliers (leverandørreskontro, control
    account 2400). Use when the person asks «hvem skylder oss penger?»,
    «kundespesifikasjon», «leverandørspesifikasjon», «aldersfordelt saldoliste»,
    or «åpne poster».

    ``per`` is the cutoff date (defaults to today in Norway). ``fra`` is the
    optional start date for period debit/credit movements (defaults to
    1 January of ``per``'s year). For each party, returns opening balance,
    period debit and credit, closing open balance, the open items list, and
    aging buckets (``ikke_forfalt``, ``dager_1_30``, ``dager_31_60``,
    ``dager_61_90``, ``over_90``) computed from linked issued invoice due dates
    where available and transaction dates otherwise.

    Natural sign convention: positive amounts represent money owed by a
    customer (for ``kunde``) or money owed to a supplier (for ``leverandor``).
    For every party, the five aging buckets sum to ``closing_balance`` to the
    exact øre, and ``totals.closing_balance + unallocated_balance`` equals
    ``control_account_balance`` (the exact GL balance on 1500/2400 as of
    ``per``). ``reconciles`` is true when ``unallocated_balance`` is zero.

    Returns 422 ``invalid_report_period`` if ``fra > per``. Amounts are
    decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    party_type = PartyType.KUNDE if type == "kunde" else PartyType.LEVERANDOR
    res = await statutory.subledger(
        db,
        company=context.company,
        party_type=party_type,
        as_of=per,
        period_start=fra,
        include_zero=inkluder_null,
    )
    return SubledgerResponse(
        company_id=context.company.id,
        party_type=res.party_type,
        as_of=res.as_of,
        period_start=res.period_start,
        control_accounts=list(res.control_accounts),
        parties=[
            SubledgerPartyResponse(
                party_id=p.party_pk,
                party_number=p.party_number,
                name=p.name,
                orgnr=p.orgnr,
                balance_account=p.balance_account,
                opening_balance=p.opening_balance,
                period_debit=p.period_debit,
                period_credit=p.period_credit,
                closing_balance=p.closing_balance,
                aging=AgingBreakdownResponse(
                    ikke_forfalt=p.aging.ikke_forfalt,
                    dager_1_30=p.aging.dager_1_30,
                    dager_31_60=p.aging.dager_31_60,
                    dager_61_90=p.aging.dager_61_90,
                    over_90=p.aging.over_90,
                ),
                open_items=[
                    OpenItemResponse(
                        reference=it.reference,
                        document_date=it.document_date,
                        due_date=it.due_date,
                        days_overdue=it.days_overdue,
                        amount=it.amount,
                        description=it.description,
                    )
                    for it in p.open_items
                ],
            )
            for p in res.parties
        ],
        totals=SubledgerTotalsResponse(
            opening_balance=res.totals.opening_balance,
            period_debit=res.totals.period_debit,
            period_credit=res.totals.period_credit,
            closing_balance=res.totals.closing_balance,
            aging=AgingBreakdownResponse(
                ikke_forfalt=res.totals.aging.ikke_forfalt,
                dager_1_30=res.totals.aging.dager_1_30,
                dager_31_60=res.totals.aging.dager_31_60,
                dager_61_90=res.totals.aging.dager_61_90,
                over_90=res.totals.aging.over_90,
            ),
        ),
        control_account_balance=res.control_account_balance,
        unallocated_balance=res.unallocated_balance,
        reconciles=res.reconciles,
    )


@router.get("/companies/{company_id}/regnskap/reskontro/pdf", openapi_extra=KEY_READ)
async def subledger_pdf(
    context: CurrentCompany,
    db: DbSession,
    type: Literal["kunde", "leverandor"] = "kunde",
    per: date | None = None,
    fra: date | None = None,
    inkluder_null: bool = False,
) -> Response:
    """Download Kunde- eller leverandørspesifikasjon with aging buckets as A4 landscape PDF.

    Returns 422 ``invalid_report_period`` if ``fra > per``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    party_type = PartyType.KUNDE if type == "kunde" else PartyType.LEVERANDOR
    res = await statutory.subledger(
        db,
        company=context.company,
        party_type=party_type,
        as_of=per,
        period_start=fra,
        include_zero=inkluder_null,
    )
    content = report_pdf.render_subledger_pdf(context.company, res)
    prefix = "kundespesifikasjon" if party_type is PartyType.KUNDE else "leverandorspesifikasjon"
    filename = f"{prefix}-{res.as_of.isoformat()}.pdf"
    return _pdf_response(content, filename)


@router.get("/companies/{company_id}/regnskap/reskontro/csv", openapi_extra=KEY_READ)
async def subledger_csv(
    context: CurrentCompany,
    db: DbSession,
    type: Literal["kunde", "leverandor"] = "kunde",
    per: date | None = None,
    fra: date | None = None,
    inkluder_null: bool = False,
) -> Response:
    """Download Kunde- eller leverandørspesifikasjon as Excel-compatible Norwegian CSV.

    UTF-8 BOM, semicolon-delimited, comma decimals, including both the aged
    party summary reconciled to 1500/2400 and the underlying open items table.
    Returns 422 ``invalid_report_period`` if ``fra > per``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    party_type = PartyType.KUNDE if type == "kunde" else PartyType.LEVERANDOR
    res = await statutory.subledger(
        db,
        company=context.company,
        party_type=party_type,
        as_of=per,
        period_start=fra,
        include_zero=inkluder_null,
    )
    content = report_csv.render_subledger_csv(context.company, res)
    prefix = "kundespesifikasjon" if party_type is PartyType.KUNDE else "leverandorspesifikasjon"
    filename = f"{prefix}-{res.as_of.isoformat()}.csv"
    return _csv_response(content, filename)


# --- 5. MVA-spesifikasjon routes --------------------------------------------------


@router.get("/companies/{company_id}/regnskap/mva-spesifikasjon", openapi_extra=KEY_READ)
async def vat_report(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
) -> VatReportResponse:
    """MVA-spesifikasjon (VAT specification per date range, bokføringsloven § 5 nr. 5).

    Summarises every VAT-coded posted line with ``gl_posting_date`` in
    ``[fra, til]`` by Norwegian SAF-T VAT code (code, description, direction,
    rate, basis, VAT amount, line count) and lists all underlying posted
    voucher lines. Use when the person asks for «mva-rapport»,
    «mva-spesifikasjon», or a VAT breakdown for any date range or termin.

    Defaults to the company's latest financial year when ``fra`` and ``til``
    are omitted. ``total_output_vat`` and ``total_input_vat`` are exact booked
    sums in øre; ``net_vat`` is ``total_output_vat - total_input_vat``
    (positive = payable, negative = refundable). Note that the formal
    MVA-melding sent to Skatteetaten rounds each specification line to whole
    kroner (see ``myntos-mva``), whereas this specification shows exact øre
    from the books.

    Returns 422 ``invalid_report_period`` if only one date is provided or
    ``fra > til``. Amounts are decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date = await statutory.resolve_period(db, context.company, fra, til)
    res = await statutory.vat_report(
        db, company=context.company, start_date=start_date, end_date=end_date
    )
    return VatReportResponse(
        company_id=context.company.id,
        start_date=res.start_date,
        end_date=res.end_date,
        summary=[
            VatSummaryRowResponse(
                standard_tax_code=s.standard_tax_code,
                tax_code=s.tax_code,
                description=s.description,
                side=s.side,
                is_reportable=s.is_reportable,
                rate=s.rate,
                vat_specification=s.vat_specification,
                basis=s.basis,
                vat_amount=s.vat_amount,
                line_count=s.line_count,
            )
            for s in res.summary
        ],
        lines=[
            VatLineDetailResponse(
                gl_posting_date=ln.gl_posting_date,
                transaction_date=ln.transaction_date,
                voucher_id=ln.voucher_id,
                voucher_no=ln.voucher_no,
                journal=ln.journal,
                account_number=ln.account_number,
                account_description=ln.account_description,
                description=ln.description,
                party_name=ln.party_name,
                tax_code=ln.tax_code,
                standard_tax_code=ln.standard_tax_code,
                is_reportable=ln.is_reportable,
                vat_specification=ln.vat_specification,
                rate=ln.rate,
                basis=ln.basis,
                output_vat=ln.output_vat,
                input_vat=ln.input_vat,
                net_vat=ln.net_vat,
            )
            for ln in res.lines
        ],
        total_output_vat=res.total_output_vat,
        total_input_vat=res.total_input_vat,
        net_vat=res.net_vat,
    )


@router.get("/companies/{company_id}/regnskap/mva-spesifikasjon/pdf", openapi_extra=KEY_READ)
async def vat_report_pdf(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
) -> Response:
    """Download MVA-spesifikasjon (VAT report) as an A4 landscape PDF.

    Includes both the summary by SAF-T VAT code and the underlying posted
    voucher lines. Returns 422 ``invalid_report_period`` for an invalid period.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date = await statutory.resolve_period(db, context.company, fra, til)
    res = await statutory.vat_report(
        db, company=context.company, start_date=start_date, end_date=end_date
    )
    content = report_pdf.render_vat_report_pdf(context.company, res)
    filename = f"mva-spesifikasjon-{start_date.isoformat()}-{end_date.isoformat()}.pdf"
    return _pdf_response(content, filename)


@router.get("/companies/{company_id}/regnskap/mva-spesifikasjon/csv", openapi_extra=KEY_READ)
async def vat_report_csv(
    context: CurrentCompany,
    db: DbSession,
    fra: date | None = None,
    til: date | None = None,
) -> Response:
    """Download MVA-spesifikasjon (VAT report) as Excel-compatible Norwegian CSV.

    UTF-8 BOM, semicolon-delimited, comma decimals, containing the SAF-T VAT
    code summary followed by all underlying posted voucher lines. Returns 422
    ``invalid_report_period`` for an invalid period. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    start_date, end_date = await statutory.resolve_period(db, context.company, fra, til)
    res = await statutory.vat_report(
        db, company=context.company, start_date=start_date, end_date=end_date
    )
    content = report_csv.render_vat_report_csv(context.company, res)
    filename = f"mva-spesifikasjon-{start_date.isoformat()}-{end_date.isoformat()}.csv"
    return _csv_response(content, filename)
