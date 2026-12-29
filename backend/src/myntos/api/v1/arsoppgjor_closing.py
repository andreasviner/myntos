"""Financial year listing, årsavslutning (year-end close/reopen), and oppløsning routes.

Split from :mod:`myntos.api.v1.arsoppgjor` and mounted onto its router so
opening-balance intake and year-end closing stay modular while preserving the
exact HTTP surface and ``arsoppgjor._today`` test hooks.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.api.v1 import arsoppgjor as _arsoppgjor_module
from myntos.api.v1._findings import FindingResponse
from myntos.api.v1._findings import localize_findings as _findings
from myntos.api.v1.arsoppgjor import PostedVoucherResponse, _posted, _refused
from myntos.domain.arsoppgjor import closing, winding_up
from myntos.domain.arsoppgjor.errors import YearNotClosableError
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.models import Company

router = APIRouter(tags=["arsoppgjor"])

_OptionalYear = Annotated[int | None, Query(ge=2000, le=2100)]


def _current_today() -> date:
    """Resolve Oslo 'today' via ``arsoppgjor._today`` so clock monkeypatches stay effective."""
    return _arsoppgjor_module._today()


# --- Regnskapsår og årsavslutning ----------------------------------------------------


class YearEventResponse(BaseModel):
    action: str
    occurred_at: datetime
    user_id: int | None
    reason: str | None
    result: Decimal | None
    tax: Decimal | None
    deferred_tax: Decimal | None = None


class YearResponse(BaseModel):
    company_id: int
    year: int
    start_date: date
    end_date: date
    closed: bool
    closed_at: datetime | None
    events: list[YearEventResponse]


@router.get("/companies/{company_id}/regnskapsaar", openapi_extra=KEY_READ)
async def list_years(context: CurrentCompany, db: DbSession) -> list[YearResponse]:
    """The company's financial years (regnskapsår), open and closed, oldest first.

    Each year has its dates, whether it is closed (avsluttet), and the log of
    every close and reopening with who did it and, for a reopening, why. A
    closed year takes no new entries: anything dated in it is refused until it
    is reopened. Use this to pick the year for the year-end close, the SAF-T
    export or the opening balance. Any role that can read the books may call it.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    return [
        YearResponse(
            company_id=context.company.id,
            year=item.year,
            start_date=item.start_date,
            end_date=item.end_date,
            closed=item.closed_at is not None,
            closed_at=item.closed_at,
            events=[
                YearEventResponse(
                    action=e.action,
                    occurred_at=e.occurred_at,
                    user_id=e.user_id,
                    reason=e.reason,
                    result=e.result,
                    tax=e.tax,
                    deferred_tax=e.deferred_tax,
                )
                for e in item.events
            ],
        )
        for item in await closing.list_years(db, company=context.company)
    ]


class PlannedLineResponse(BaseModel):
    account_number: str
    description: str
    debit: Decimal
    credit: Decimal


class ClosingPlanResponse(BaseModel):
    company_id: int
    year: int
    organisation_form: str | None
    closed: bool
    closed_at: datetime | None
    revenue: Decimal
    costs: Decimal
    result_before_tax: Decimal
    tax: Decimal
    deferred_tax: Decimal = Decimal("0.00")
    deferred_tax_liability: Decimal = Decimal("0.00")
    deferred_tax_asset: Decimal = Decimal("0.00")
    temporary_differences: Decimal | None = None
    recognize_deferred_tax_asset: bool = False
    result: Decimal
    tax_lines: list[PlannedLineResponse]
    disposition_lines: list[PlannedLineResponse]
    closable: bool
    findings: list[FindingResponse]


def _plan(company_id: int, plan: closing.ClosingPlan) -> ClosingPlanResponse:
    def lines(items: list[closing.PlannedLine]) -> list[PlannedLineResponse]:
        return [
            PlannedLineResponse(
                account_number=i.account_number,
                description=i.description,
                debit=i.debit,
                credit=i.credit,
            )
            for i in items
        ]

    return ClosingPlanResponse(
        company_id=company_id,
        year=plan.year,
        organisation_form=plan.organisation_form,
        closed=plan.closed_at is not None,
        closed_at=plan.closed_at,
        revenue=plan.revenue,
        costs=plan.costs,
        result_before_tax=plan.result_before_tax,
        tax=plan.tax,
        deferred_tax=plan.deferred_tax,
        deferred_tax_liability=plan.deferred_tax_liability,
        deferred_tax_asset=plan.deferred_tax_asset,
        temporary_differences=plan.temporary_differences,
        recognize_deferred_tax_asset=plan.recognize_deferred_tax_asset,
        result=plan.result,
        tax_lines=lines(plan.tax_lines),
        disposition_lines=lines(plan.disposition_lines),
        closable=plan.closable,
        findings=_findings(plan.findings),
    )


async def _default_closing_year(db: DbSession, company: Company) -> int:
    """Pick the earliest open financial year (matching ``/arsavslutning/``), else latest."""
    years = await closing.list_years(db, company=company)
    for item in years:
        if item.closed_at is None:
            return item.year
    if years:
        return years[-1].year
    return _current_today().year - 1


@router.get("/companies/{company_id}/arsavslutning", openapi_extra=KEY_READ)
async def closing_plan(
    context: CurrentCompany,
    db: DbSession,
    aar: _OptionalYear = None,
    skattekostnad: Annotated[Decimal, Query()] = Decimal("0.00"),
    midlertidige_forskjeller: Annotated[Decimal | None, Query()] = None,
    balansefor_utsatt_skattefordel: Annotated[bool, Query()] = False,
) -> ClosingPlanResponse:
    """What closing financial year ``aar`` would do (årsavslutning), without doing it.

    When ``aar`` is omitted, defaults to the company's earliest open financial
    year (matching ``/arsavslutning/``), or its latest financial year if all are
    closed.

    Closing a year moves its result (income minus costs) onto equity, so the
    next year opens its income and cost accounts at zero, and then locks the
    year so nothing more can be posted in it. This is the review step: the
    year's ``revenue``, ``costs``, ``result_before_tax``, ``tax``,
    ``deferred_tax``, and ``result``, the vouchers the close would post
    (``tax_lines``, ``disposition_lines``) and ``findings``. Show it to the
    person before ``POST /arsavslutning``, with the same ``skattekostnad`` and
    optional deferred tax parameters.

    For an AS, optional ``midlertidige_forskjeller`` calculates deferred tax
    (utsatt skatt) at 22 % against existing balances on ``2120`` (Utsatt skatt)
    and ``1070`` (Utsatt skattefordel), posting the change on ``8320`` (Endring
    i utsatt skatt). Negative temporary differences (net deferred tax asset) are
    only capitalized onto ``1070`` when ``balansefor_utsatt_skattefordel=true``
    (default false per NRS 8 small-company rule).

    How the result is placed depends on the organisation form, read off the
    company's registration in Enhetsregisteret rather than asked:

    - AS (aksjeselskap, limited company): payable tax cost in ``skattekostnad``
      (8300 against 2500) and optional deferred tax change (8320 against 2120 or
      1070). A profit then covers any uncovered loss from earlier years (udekket
      tap, 8990/2080) and the rest goes to other equity (8960/2050). A loss is
      covered by other equity as far as it goes and the rest is carried as
      udekket tap, rather than driving 2050 negative.
    - ENK (enkeltpersonforetak, sole proprietorship): no tax, since the owner
      is the taxpayer. The result and the year's private drawings on 2060 go
      straight to equity (8800/2050).
    - Any other form is refused by name: their rules for dividing a result
      differ, and an AS disposition would be a confident wrong answer.

    ``closable`` is false while a ``feil`` finding stands: ``allerede_avsluttet``,
    ``aaret_er_ikke_over`` (a year closes after its last day, Oslo time),
    ``tidligere_aar_aapent`` (years close in order, because a year's opening
    equity comes from the one before), ``ukjent_organisasjonsform``,
    ``organisasjonsform_ikke_stottet``, ``ugyldig_skatt``, ``skatt_for_enk``,
    ``ugyldig_utsatt_skatt``, ``utsatt_skatt_for_enk`` and
    ``allerede_disponert`` (the closing accounts already carry postings).
    Notes (``merknad``) to show: ``ingen_skattekostnad``,
    ``utsatt_skattefordel_ikke_balansefort``, ``privatkonto_i_as``,
    ``mva_ikke_gjort_opp`` (a VAT period of the year is not settled, and cannot
    be once the year is closed), ``ingen_inngaende_balanse``, and
    ``avskrivning_ikke_fort`` / ``avskrivning_utdatert`` (the anleggsregister's
    depreciation for the year is not posted, or is posted and out of date;
    ``/anlegg/avskrivning``).

    404 ``financial_year_not_found`` for a year the company does not keep in
    Myntos. Needs read access only.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar if aar is not None else await _default_closing_year(db, context.company)
    plan = await closing.plan_closing(
        db,
        company=context.company,
        year=year,
        today=_current_today(),
        tax=skattekostnad,
        temporary_differences=midlertidige_forskjeller,
        recognize_deferred_tax_asset=balansefor_utsatt_skattefordel,
    )
    return _plan(context.company.id, plan)


class CloseYearRequest(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    skattekostnad: Decimal = Decimal("0.00")
    midlertidige_forskjeller: Decimal | None = None
    balansefor_utsatt_skattefordel: bool = False
    # The review step's confirmation. A close posts vouchers and locks the year
    # for every colleague; a request that did not come through the review is
    # refused rather than taken as consent.
    bekreftet: bool = False


class CloseYearResponse(ClosingPlanResponse):
    vouchers: list[PostedVoucherResponse]


@router.post(
    "/companies/{company_id}/arsavslutning",
    status_code=status.HTTP_201_CREATED,
    response_model=None,
    openapi_extra=key_post("avslutte et regnskapsår"),
)
async def close_year(
    payload: CloseYearRequest, context: CurrentCompany, db: DbSession, user: CurrentUser
) -> CloseYearResponse | JSONResponse:
    """Close a financial year (årsavslutning): post the result onto equity and lock the year.

    Body: ``aar``; ``skattekostnad``, an AS's tax cost for the year as a
    decimal string (``"0.00"`` for none, and always for an ENK); and
    ``bekreftet``, the person's yes to the review. Call
    ``GET /arsavslutning?aar=&skattekostnad=`` with the same figures first and
    show it. Without ``bekreftet: true`` the request is refused (422
    ``confirmation_required``) rather than taken as consent, because a close
    posts vouchers and locks the year for every colleague.

    The plan is worked out again here, so what is posted is what the rules say
    at this moment, not what a page showed a minute ago. Up to two vouchers in
    the ``AVS`` journal, dated the year's last day (the tax cost, then the
    disposition), then the lock: nothing can be posted with a date in the year,
    by anyone in the company, and its account groupings in the kontoplan are
    fixed, until the year is reopened. The close is logged with who did it and
    the figures, and the next year is opened. Closing does not file anything:
    the annual accounts and the tax return are separate.

    Answers 201 with the plan as posted and ``vouchers``. Refusals: 422
    ``year_not_closable`` with ``findings`` (the blocking codes
    ``GET /arsavslutning`` documents) and 404 ``financial_year_not_found``.

    Needs ``ledger:close`` (an administrator or owner). For an API key it
    needs the ``post`` scope, and answers 202 ``approval_pending`` when the
    person approves the key's posts one by one.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    if not payload.bekreftet:
        return _refused(
            "årsavslutningen må bekreftes etter at den er gjennomgått",
            "confirmation_required",
            [],
        )
    try:
        plan, posted = await closing.close_year(
            db,
            company=context.company,
            year=payload.aar,
            today=_current_today(),
            tax=payload.skattekostnad,
            temporary_differences=payload.midlertidige_forskjeller,
            recognize_deferred_tax_asset=payload.balansefor_utsatt_skattefordel,
            created_by_user_id=user.id,
        )
    except YearNotClosableError as error:
        msg = f"regnskapsåret {payload.aar} kan ikke avsluttes ennå. Se funnene"
        return _refused(msg, "year_not_closable", error.findings)
    summary = _plan(context.company.id, plan).model_dump()
    summary["closed"] = True
    return CloseYearResponse(**summary, vouchers=[_posted(context.company.id, t) for t in posted])


class ReopenYearRequest(BaseModel):
    aar: int = Field(ge=2000, le=2100)
    begrunnelse: str = Field(default="", max_length=1000)
    # That the årsregnskap for the year has not been fastsatt. Once it has, an
    # error is corrected in the open year instead.
    bekreftet: bool = False


class ReopenYearResponse(BaseModel):
    company_id: int
    year: int
    reversals: list[PostedVoucherResponse]


@router.post(
    "/companies/{company_id}/arsavslutning/gjenapning",
    openapi_extra=key_post("åpne et avsluttet regnskapsår igjen"),
)
async def reopen_year(
    payload: ReopenYearRequest, context: CurrentCompany, db: DbSession, user: CurrentUser
) -> ReopenYearResponse:
    """Reopen a closed financial year (gjenåpning), with a reason.

    For the ordinary case: a supplier invoice for last year turns up after the
    year was closed, before the annual accounts (årsregnskap) were adopted.
    Nothing is deleted. The closing vouchers are reversed and stay in the books
    beside their reversals, the lock is cleared, and the reopening is logged
    with the person's name and reason, so an auditor asking whether the year
    changed after it was closed gets an answer. Close it again afterwards.

    Body: ``aar``; ``begrunnelse``, the person's own reason, at least 10
    characters and at most 1000, kept in the log and shown to everyone with
    access; and ``bekreftet``, the person's confirmation that the årsregnskap
    for the year has **not** been adopted (fastsatt). Once it has, an error is
    corrected in the current year against equity, not by changing the year
    that was reported. Myntos cannot see the adoption, so this rests on the
    person's word; an agent must ask them, never assume.

    Only the latest closed year can be reopened, because a later closed year's
    opening rests on this one's closing. Answers 200 with ``reversals``.
    Refusals: 409 ``year_not_reopenable`` (the year is open, or a later year is
    closed and must be reopened first), 422 ``reopening_reason_required``
    (reason too short, or ``bekreftet`` not true) and 404
    ``financial_year_not_found``.

    Needs ``ledger:close`` (an administrator or owner). For an API key it
    needs the ``post`` scope, and answers 202 ``approval_pending`` when the
    person approves the key's posts one by one.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    reversals = await closing.reopen_year(
        db,
        company=context.company,
        year=payload.aar,
        reason=payload.begrunnelse,
        confirmed=payload.bekreftet,
        created_by_user_id=user.id,
    )
    return ReopenYearResponse(
        company_id=context.company.id,
        year=payload.aar,
        reversals=[_posted(context.company.id, t) for t in reversals],
    )


# --- Oppløsning ------------------------------------------------------------------------


class WindUpRequest(BaseModel):
    # The last day of the books: the day the last thing happened in the
    # company, usually the payout to the shareholders.
    siste_dag: date
    # That the company has been dissolved (oppløst). Ending the books changes
    # what may be posted for every colleague and what the skattemelding is, so
    # a request that did not come through the page's question is refused.
    bekreftet: bool = False


class WindUpResponse(BaseModel):
    company_id: int
    # The last day of the books, or null while the company is in business.
    last_day: date | None
    # The financial year that ends on it.
    year: int | None
    year_closed: bool


def _wound_up(company_id: int, state: winding_up.WindingUp) -> WindUpResponse:
    return WindUpResponse(
        company_id=company_id,
        last_day=state.last_day,
        year=state.year,
        year_closed=state.year_closed,
    )


@router.post(
    "/companies/{company_id}/arsavslutning/opplosning",
    response_model=None,
    openapi_extra=key_post("avslutte regnskapet fordi selskapet er oppløst"),
)
async def wind_up(
    payload: WindUpRequest, context: CurrentCompany, db: DbSession, user: CurrentUser
) -> WindUpResponse | JSONResponse:
    """End the books on the company's last day, because it has been dissolved (oppløsning).

    For an aksjeselskap that has been wound up (oppløst, aksjeloven kapittel
    16): its debts paid, what was left paid out to the shareholders, and the
    company deleted or about to be deleted from Enhetsregisteret. Its last
    financial year then ends on ``siste_dag`` instead of 31 December, so it
    can be closed the day after (``POST /arsavslutning``), and that year's
    skattemelding is filed early, as a forhåndsfastsetting
    (``GET /skattemelding`` says ``forhaandsfastsetting: true``), which
    skatteforvaltningsloven § 8-2 asks for before the company is gone.

    Body: ``siste_dag``, the last day of the books as an ISO date, which is the
    person's to say: the day the last thing happened in the company, usually
    the payout to the shareholders, not necessarily the day Brønnøysund
    deleted it; and ``bekreftet``, the person's yes that the company has been
    dissolved. Without ``bekreftet: true`` it is refused (422
    ``confirmation_required``).

    From then on nothing can be posted after ``siste_dag`` (422
    ``period_outside_books`` on any posting), closing the year opens no next
    one, and ``last_day`` is on the company (``wound_up_on`` in
    ``GET /companies/{company_id}``). Logged in the year's events
    (``GET /regnskapsaar``, action ``opplost``). Undone with
    ``POST /arsavslutning/opplosning/angre`` while the year is open.

    Refusals: 409 ``winding_up_conflict`` (the books already end on another
    day, the year is closed, a later year exists, or entries are dated after
    the day; the message says which and how many); 422
    ``invalid_winding_up_date`` (a day in the future, or the year's first
    day); 404 ``financial_year_not_found`` for a year the company does not
    keep in Myntos.

    Needs ``ledger:close`` (an administrator or owner). For an API key it needs
    the ``post`` scope, and answers 202 ``approval_pending`` when the person
    approves the key's posts one by one.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    if not payload.bekreftet:
        return _refused(
            "bekreft at selskapet er oppløst før regnskapet avsluttes",
            "confirmation_required",
            [],
        )
    state = await winding_up.end_books(
        db,
        company=context.company,
        last_day=payload.siste_dag,
        today=_current_today(),
        created_by_user_id=user.id,
    )
    return _wound_up(context.company.id, state)


@router.post(
    "/companies/{company_id}/arsavslutning/opplosning/angre",
    openapi_extra=key_post("angre at regnskapet er avsluttet ved oppløsning"),
)
async def undo_wind_up(context: CurrentCompany, db: DbSession, user: CurrentUser) -> WindUpResponse:
    """Undo ending the books at oppløsning: the last year runs to 31 December again.

    For a day chosen by mistake, or a company that was not dissolved after
    all. Allowed while the last year is open; the change is logged in the
    year's events (action ``opplost_angret``). To choose another day, undo and
    end the books again.

    Refusals: 409 ``winding_up_conflict`` (the books do not end early, the year
    is closed and must be reopened first, or the year's skattemelding has been
    sent to Skatteetaten as a forhåndsfastsetting, which rests on the day).

    Needs ``ledger:close`` (an administrator or owner). For an API key it needs
    the ``post`` scope, and answers 202 ``approval_pending`` when the person
    approves the key's posts one by one.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    state = await winding_up.undo(db, company=context.company, created_by_user_id=user.id)
    return _wound_up(context.company.id, state)
