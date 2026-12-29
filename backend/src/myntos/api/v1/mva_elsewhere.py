"""Routes for recording and withdrawing «Sendt fra et annet program» MVA terms."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Request

from myntos.api.deps import (
    CurrentCaller,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
    require_key_post_scope,
)
from myntos.core.clock import oslo_today as _today
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.errors import ClosedFinancialYearError
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.mva import elsewhere, service
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import (
    InvalidFilingDateError,
    NotVatRegisteredError,
    PeriodNotOverError,
)
from myntos.domain.mva.models import MvaFiling

from .mva_helpers import (
    _filing_response,
    _require_fileable,
    _snapshot_unit,
    _term_applicable,
)
from .mva_schemas import (
    ElsewherePayload,
    FilingResponse,
    WithdrawElsewherePayload,
    YearElsewherePayload,
    YearElsewhereResponse,
)

router = APIRouter()


@router.post(
    "/companies/{company_id}/mva/termin/annet-program",
    openapi_extra=key_write(
        "merke en mva-termin som sendt fra et annet program",
        post_when_body="book_settlement",
        post_label="merke en mva-termin som sendt fra et annet program og bokføre mva-oppgjøret",
    ),
)
async def mark_filed_elsewhere(
    payload: ElsewherePayload,
    request: Request,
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
    is made from one. Set ``book_settlement: true`` (only when ``voucher_id``
    is omitted) to also post the period's MVA settlement voucher moving
    2700/2710/2711 onto 2740 Oppgjørskonto mva; useful when the vouchers for
    the period were entered in Myntos rather than migrated with a settlement
    voucher from SAF-T.

    The answer is a filing with status ``annet_program`` and ``elsewhere`` set.
    It is a statement, not a filing: ``POST
    /companies/{company_id}/mva/innsendinger/{filing_id}/angre`` takes it back
    (and can optionally reverse any settlement voucher booked here).

    **Agent key scopes:** needs ``write`` when ``book_settlement`` is ``false``
    (default). Because ``book_settlement: true`` posts an immutable ledger
    voucher, an agent key MUST hold the ``post`` scope (403 ``missing_scope``
    for a write-only key, or 202 ``approval_pending`` on ``/godkjenning/`` when
    ``post`` is set to ask-first).

    Refusals: 403 ``missing_scope`` (write-only key with ``book_settlement:
    true``); 409 ``not_vat_registered``; 409 ``period_not_over``; 409
    ``already_filed`` when Myntos filed the period itself; 409
    ``filed_elsewhere`` when it is recorded already; 422
    ``invalid_filing_date`` for a day in the future or before the period
    ended; 422 ``invalid_period`` (including ``book_settlement: true`` together
    with ``voucher_id``) or ``unknown_naering``; 404
    ``voucher_not_found`` when ``voucher_id`` is not an imported VAT
    settlement of this company. Needs ``ledger:write``, as filing does.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if payload.book_settlement:
        require_key_post_scope(caller, request)
    company = context.company
    setup = await naering_module.load(db, company)
    chosen = await service.effective_naering_for_year(
        db, company, setup.get(payload.naering), setup, payload.aar
    )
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
        book_settlement=payload.book_settlement,
    )
    paid = await service.payments(db, company, [filing])
    info_map = (
        await service.settlement_voucher_info(db, company, [filing.settlement_transaction_pk])
        if filing.settlement_transaction_pk is not None
        else {}
    )
    return _filing_response(
        filing,
        settlement=paid.get(filing.id),
        settlement_info=(
            info_map.get(filing.settlement_transaction_pk)
            if filing.settlement_transaction_pk is not None
            else None
        ),
    )


@router.post(
    "/companies/{company_id}/mva/aar/annet-program",
    openapi_extra=key_write(
        "merke alle avsluttede mva-terminer i et år som sendt fra et annet program",
        post_when_body="book_settlement",
        post_label=(
            "merke avsluttede mva-terminer i et år som sendt fra et annet program "
            "og bokføre mva-oppgjørene"
        ),
    ),
)
async def mark_year_filed_elsewhere(
    payload: YearElsewherePayload,
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> YearElsewhereResponse:
    """Mark every open ended VAT period in ``aar`` as filed from another program.

    Use when closing off a prior year after moving to Myntos (whether books
    were imported from another program or started fresh in a later year), so
    all ended periods in that year stop appearing as unfiled/overdue in one
    step instead of marking six or twelve periods one by one.

    Every applicable ended period in ``aar`` that is neither filed in Myntos
    nor already marked ``annet_program`` is recorded with ``filed_on`` set to
    the period's statutory deadline (clamped to today). When an imported SAF-T
    VAT settlement voucher matches a period (``elsewhere_proposal``), that
    voucher and its amount are linked automatically; otherwise ``amount`` is
    omitted so Myntos does not invent an unpaid amount. Already-filed and
    already-marked periods are skipped idempotently (``skipped_count``).

    Nothing is sent to Skatteetaten and no ledger vouchers are posted unless
    ``book_settlement: true`` is explicitly passed on an open financial year.
    Each created record is undoable via
    ``POST /companies/{company_id}/mva/innsendinger/{filing_id}/angre``.

    **Agent key scopes:** needs ``write`` when ``book_settlement`` is ``false``
    (default). When ``book_settlement: true``, an agent key MUST hold ``post``
    (403 ``missing_scope`` for a write-only key; 202 ``approval_pending`` when
    ``post`` is ask-first).

    Refusals: 403 ``permission_denied`` (needs ``ledger:write``); 403
    ``missing_scope`` (write-only key with ``book_settlement: true``); 409
    ``company_orgnr_required``; 409 ``not_vat_registered`` when the company was
    not VAT-applicable during ``aar``; 409 ``period_not_over`` when no
    applicable period in ``aar`` has ended yet; 409 ``closed_financial_year``
    when ``book_settlement: true`` is requested for a closed year; 422
    ``unknown_naering``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if payload.book_settlement:
        require_key_post_scope(caller, request)
    # Serialize concurrent bulk-year markings and settings/year-close changes
    # so repeated calls stay strictly idempotent (skipping already-closed terms).
    company = await naering_module.lock_company(db, context.company)
    require_company_orgnr(company, feature="MVA-melding")
    setup = await naering_module.load(db, company)
    chosen = setup.get(payload.naering)
    year = payload.aar
    if chosen.category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT and (
        not vatstatus.was_registered_during(company, date(year, 1, 1), date(year, 12, 31))
    ):
        raise NotVatRegisteredError(
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret for dette året."
        )
    closed_at = await service.financial_year_closed_at(db, company, year)
    if payload.book_settlement and closed_at is not None:
        raise ClosedFinancialYearError(
            f"regnskapsåret {year} er avsluttet, så mva-oppgjør kan ikke bokføres der"
        )

    today = _today()
    register_unit = await _snapshot_unit(db, company)
    summaries = await service.year_overview(db, company, year, chosen, setup)
    proposals = await elsewhere.proposals(db, company, summaries, setup)

    ended_applicable: list[service.PeriodSummary] = []
    for summary in summaries:
        proposal = proposals.get(summary.termin.index)
        has_records = (
            summary.latest is not None or len(summary.melding.lines) > 0 or proposal is not None
        )
        if not _term_applicable(
            company,
            summary.termin,
            category=chosen.category,
            register_unit=register_unit,
            has_records=has_records,
        ):
            continue
        if chosen.category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT and (
            not vatstatus.was_registered_during(company, summary.termin.start, summary.termin.end)
        ):
            continue
        if service.is_past(summary.termin, today):
            ended_applicable.append(summary)

    if not ended_applicable:
        raise PeriodNotOverError(f"ingen terminer i {year} er avsluttet ennå")

    key_id = caller.key.key.id if caller.key is not None else None
    created: list[MvaFiling] = []
    skipped_count = 0
    for summary in ended_applicable:
        if summary.closed:
            skipped_count += 1
            continue
        proposal = proposals.get(summary.termin.index)
        filed_on = summary.deadline
        if filed_on > today:
            filed_on = today
        if filed_on <= summary.termin.end:
            filed_on = min(summary.termin.end + timedelta(days=1), today)
        filing = await elsewhere.record(
            db,
            company=company,
            naering=chosen,
            setup=setup,
            termin=summary.termin,
            filed_on=filed_on,
            amount=proposal.amount if proposal is not None else None,
            voucher_id=proposal.voucher_pk if proposal is not None else None,
            user_id=user.id,
            key_id=key_id,
            book_settlement=payload.book_settlement and proposal is None,
        )
        created.append(filing)

    paid = await service.payments(db, company, created) if created else {}
    settlement_pks = [
        f.settlement_transaction_pk for f in created if f.settlement_transaction_pk is not None
    ]
    info_map = (
        await service.settlement_voucher_info(db, company, settlement_pks) if settlement_pks else {}
    )
    return YearElsewhereResponse(
        company_id=company.id,
        year=year,
        naering=chosen.category.value,
        marked_count=len(created),
        skipped_count=skipped_count,
        filings=[
            _filing_response(
                filing,
                settlement=paid.get(filing.id),
                settlement_info=(
                    info_map.get(filing.settlement_transaction_pk)
                    if filing.settlement_transaction_pk is not None
                    else None
                ),
            )
            for filing in created
        ],
    )


@router.post(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/angre",
    openapi_extra=key_write(
        "angre at en mva-termin er merket som sendt fra et annet program",
        post_when_body="reverse_settlement",
        post_label=(
            "angre merking av mva-termin som sendt fra et annet program "
            "og reversere mva-oppgjørsbilaget"
        ),
    ),
)
async def withdraw_filed_elsewhere(
    filing_id: int,
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
    payload: WithdrawElsewherePayload | None = None,
) -> FilingResponse:
    """Take back a «Sendt fra et annet program» statement («Angre»).

    For a statement made by mistake, and for the day a correction of such a
    period is to be filed from Myntos: take it back, check, send. The record
    stays, with status ``opphevet`` and ``elsewhere.withdrawn_at``, so the
    period's history still says who said what. A filing Myntos sent itself is
    never withdrawn this way; a filed melding is only ever replaced by a newer
    one.

    **Settlement vouchers:** when the statement also booked a Myntos MVA
    settlement voucher (``settlement_voucher_id``), the response reports
    ``had_settlement_voucher: true`` and ``settlement_voucher_no``. By default
    (empty body or ``reverse_settlement: false``) that posted settlement
    voucher stays in the ledger (``settlement_reversed: false``). Pass
    ``{"reverse_settlement": true}`` to also post a linked mirror reversal
    voucher in the same transaction (returning ``settlement_reversed: true``,
    ``reversal_voucher_id``, and ``reversal_voucher_no``). Imported SAF-T
    settlement vouchers (``elsewhere.voucher_id``) are never reversed here.

    **Agent key scopes:** needs ``write`` when ``reverse_settlement`` is
    ``false`` or omitted. Passing ``reverse_settlement: true`` posts an
    immutable reversal voucher and therefore requires the ``post`` scope (403
    ``missing_scope`` for a write-only key; 202 ``approval_pending`` when
    ``post`` is ask-first).

    Refusals: 403 ``missing_scope`` (write-only key with
    ``reverse_settlement: true``); 404 ``filing_not_found``, also for another
    company's filing; 409 ``not_filed_elsewhere`` for anything but a standing
    statement; 409 ``closed_financial_year`` or 409 ``period_locked`` when
    ``reverse_settlement: true`` targets a closed year or locked month. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    reverse_settlement = payload.reverse_settlement if payload is not None else False
    if reverse_settlement:
        require_key_post_scope(caller, request)
    filing = await service.get_filing(db, context.company, filing_id)
    outcome = await elsewhere.withdraw(
        db,
        filing,
        company=context.company,
        # The key's person approved the request, so it is theirs either way;
        # the key id says it went through an agent.
        user_id=user.id,
        key_id=caller.key.key.id if caller.key is not None else None,
        reverse_settlement=reverse_settlement,
    )
    filing = await service.get_filing(db, context.company, filing_id)
    return _filing_response(filing, withdraw_result=outcome)
