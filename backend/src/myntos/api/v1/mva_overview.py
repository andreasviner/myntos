"""Overview, settings, second-melding, period detail, reconciliation, and XML routes for MVA."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response

from myntos import __version__
from myntos.api.deps import KEY_READ, CurrentCompany, DbSession, key_write
from myntos.core.clock import oslo_today as _today
from myntos.core.config import get_settings
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.mva import elsewhere, reconciliation, service
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import MeldingNotBuildableError
from myntos.domain.mva.melding import Melding
from myntos.integrations.skatteetaten import mva_lookup

from .mva_helpers import (
    _blockers,
    _filing_response,
    _is_overdue,
    _line_response,
    _naeringer_response,
    _payment_response,
    _proposal_response,
    _settings_response,
    _snapshot_unit,
    _submission_configured,
    _term_applicable,
    _xml_download,
)
from .mva_schemas import (
    MvaReconciliationCheckResponse,
    OverviewResponse,
    PeriodResponse,
    PeriodRowResponse,
    ReconciliationFindingResponse,
    ReconciliationResponse,
    SecondNaeringPayload,
    SettingsPayload,
    SettingsResponse,
    _Index,
    _NaeringQuery,
    _Year,
)

router = APIRouter()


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
    - ``deadline``: the last day to file and to pay, moved off weekends and
      official Norwegian public holidays to the next Norwegian business day.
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
    Merverdiavgiftsregisteret and files no MVA-melding at all. ``year_closed``
    and ``year_closed_at`` say whether the financial year ``aar`` is locked in
    Myntos, and ``settlement_account_balance`` gives the live cumulative ledger
    balance on ``2740 Oppgjørskonto mva`` (positive owed, negative refundable,
    ``"0.00"`` settled). Status badges on a closed year are informational only
    and never change posted accounts or balances.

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
    active_filings = [
        active
        for summary in summaries
        if (active := summary.filed or summary.elsewhere) is not None
    ]
    paid = await service.payments(db, company, active_filings)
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
        active = summary.filed or summary.elsewhere
        settled = paid.get(active.id) if active is not None else None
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
                filed_id=(
                    summary.filed.id
                    if summary.filed is not None
                    else (
                        summary.elsewhere.id
                        if summary.elsewhere is not None and settled is not None
                        else None
                    )
                ),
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
    closed_at = await service.financial_year_closed_at(db, company, year)
    settlement_balance = await service.settlement_account_balance(db, company)
    return OverviewResponse(
        company_id=company.id,
        year=year,
        vat_registered=company.vat_registered,
        year_closed=closed_at is not None,
        year_closed_at=closed_at.isoformat() if closed_at is not None else None,
        settlement_account_balance=settlement_balance,
        settings=await _settings_response(db, company, setup),
        naering=chosen.category.value,
        naeringer=_naeringer_response(setup),
        periods=rows,
        register_lookup_available=(
            not getattr(company, "is_test", False)
            and company.has_orgnr
            and mva_lookup.is_register_configured(settings)
        ),
        status_lookup_available=(
            not getattr(company, "is_test", False)
            and company.has_orgnr
            and mva_lookup.is_status_configured(settings)
        ),
    )


async def _apply_settings_update(
    payload: SettingsPayload, context: CurrentCompany, db: DbSession
) -> SettingsResponse:
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    company = await naering_module.lock_company(db, context.company)
    require_company_orgnr(company, feature="MVA-innstillinger")
    setup = await naering_module.load(db, company)
    if payload.category is not None:
        await naering_module.guard_main_category(db, company, payload.category)
    chosen_category, chosen_period = service.resolve_settings(
        company, period_type=payload.period_type, category=payload.category
    )
    await naering_module.guard_period_type(
        db,
        company,
        new_period_type=chosen_period,
        category=chosen_category,
        is_split=setup.is_split,
        current_year=_today().year,
    )
    service.update_settings(company, period_type=payload.period_type, category=payload.category)
    await db.flush()
    return await _settings_response(db, company)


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
    answer says which it is. ``year_closed``, ``year_closed_at``, and
    ``settlement_account_balance`` report whether ``aar`` is closed and the
    current cumulative balance on ``2740 Oppgjørskonto mva``.

    Refusals: 422 ``invalid_period`` when the termin does not exist for the
    melding's period length, or is before the second melding starts; 422
    ``unknown_naering`` when the company files no melding of that category.
    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    setup = await naering_module.load(db, company)
    chosen = await service.effective_naering_for_year(db, company, setup.get(naering), setup, aar)
    period_ = chosen.termin(aar, termin)
    try:
        melding: Melding | None = await service.build_melding(db, company, period_, chosen, setup)
    except MeldingNotBuildableError:
        melding = None
    balances = await service.vat_balances(
        db,
        company,
        period_,
        include_settlement=False,
        exclude_closed_omvendt=(chosen.category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT),
    )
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
    active_for_payment = filed or marked
    paid = await service.payments(
        db, company, [active_for_payment] if active_for_payment is not None else []
    )
    register_unit = await _snapshot_unit(db, company)
    has_records = (
        bool(service.standing(filings))
        or (melding is not None and len(melding.lines) > 0)
        or proposal is not None
    )
    closed_at = await service.financial_year_closed_at(db, company, period_.year)
    settlement_balance = await service.settlement_account_balance(db, company)
    settlement_pks = [
        f.settlement_transaction_pk for f in filings if f.settlement_transaction_pk is not None
    ]
    settlement_infos = (
        await service.settlement_voucher_info(db, company, settlement_pks) if settlement_pks else {}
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
            input_account=balances.input + balances.import_input,
            difference=balances.net - reconciled,
        ),
        blockers=_blockers(
            company,
            period_,
            melding,
            category=chosen.category,
            filed_elsewhere=marked is not None,
        ),
        submission_available=(
            not getattr(company, "is_test", False)
            and company.has_orgnr
            and _submission_configured()
        ),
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
        year_closed=closed_at is not None,
        year_closed_at=closed_at.isoformat() if closed_at is not None else None,
        settlement_account_balance=settlement_balance,
        filed_elsewhere=(
            None
            if marked is None
            else _filing_response(
                marked,
                current_hash=current_hash,
                current_fastsatt=booked,
                settlement=paid.get(marked.id),
                settlement_info=(
                    settlement_infos.get(marked.settlement_transaction_pk)
                    if marked.settlement_transaction_pk is not None
                    else None
                ),
            )
        ),
        elsewhere_proposal=_proposal_response(proposal),
        filings=[
            _filing_response(
                filing,
                current_hash=current_hash,
                current_fastsatt=booked,
                settlement=paid.get(filing.id),
                settlement_info=(
                    settlement_infos.get(filing.settlement_transaction_pk)
                    if filing.settlement_transaction_pk is not None
                    else None
                ),
            )
            for filing in filings
        ],
    )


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
       the same ``naering``, flagging swings exceeding 50 % and 10 000 kr once
       at least 2 prior terms provide a non-trivial baseline (so a single small
       start-up period does not cause noisy percentage swings), unusual flips
       from payable VAT to a refund, and previously regular SAF-T codes
       dropping to 0.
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
    chosen = await service.effective_naering_for_year(db, company, setup.get(naering), setup, aar)
    period_ = chosen.termin(aar, termin)
    melding = await service.build_melding(db, company, period_, chosen, setup)
    content = melding_module.melding_xml(
        melding, reference=str(uuid.uuid4()), system_version=__version__
    )
    # Two files for one term must not overwrite each other in a downloads folder.
    suffix = f"-{chosen.category.value}" if setup.is_split else ""
    return _xml_download(content, f"mva-melding-{orgnr}-{aar}-{termin}{suffix}.xml")
