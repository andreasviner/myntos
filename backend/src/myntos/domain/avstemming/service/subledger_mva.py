"""Checks 2, 3 & 4: Kundereskontro (1500), Leverandørreskontro (2400), and MVA (2700-2740)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.avstemming.service.types import (
    CheckStatus,
    DetailMetric,
    MvaCheckDetails,
    MvaTermRow,
    ReconciliationCheck,
)
from myntos.domain.avstemming.skatt_booking import format_nok as _fmt_nok
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import statutory, vatstatus
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import reconciliation as mva_reconciliation
from myntos.domain.mva import service as mva_service
from myntos.domain.mva._unlinked_settlement import _parse_settlement_source_id
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.payments import _payable_amount
from myntos.domain.mva.periods import Termin


async def _check_subledger(
    db: AsyncSession,
    company: Company,
    *,
    party_type: PartyType,
    year: int,
    as_of: date,
) -> tuple[ReconciliationCheck, statutory.SubledgerReport]:
    report = await statutory.subledger(
        db,
        company=company,
        party_type=party_type,
        as_of=as_of,
        period_start=date(year, 1, 1),
    )
    is_customer = party_type is PartyType.KUNDE
    open_items_count = sum(len(p.open_items) for p in report.parties)
    overdue_total = (
        report.totals.aging.dager_1_30
        + report.totals.aging.dager_31_60
        + report.totals.aging.dager_61_90
        + report.totals.aging.over_90
    ).quantize(ORE)

    if is_customer:
        code = "kundereskontro"
        title = "Kundereskontro (1500)"
        accounts = report.control_accounts or (RECEIVABLES_ACCOUNT,)
        href = "/faktura/"
        label = "Åpne fakturaer"
        party_word = "kunder"
        item_word = "åpne kundefakturaer"
    else:
        code = "leverandorreskontro"
        title = "Leverandørreskontro (2400)"
        accounts = report.control_accounts or (PAYABLES_ACCOUNT,)
        href = "/leverandorfaktura/"
        label = "Åpne leverandørfakturaer"
        party_word = "leverandører"
        item_word = "åpne leverandørfakturaer"

    issues: list[str] = []
    if not report.reconciles:
        issues.append(
            f"Ufordelt differanse på {_fmt_nok(report.unallocated_balance)} på samlekonto "
            f"{', '.join(accounts)} som mangler kobling til part."
        )
    if overdue_total > ZERO:
        issues.append(f"Herav forfalt per {as_of:%d.%m.%Y}: {_fmt_nok(overdue_total)}.")

    status: CheckStatus = "avstemt" if report.reconciles else "avvik"
    if report.reconciles:
        summary = (
            f"Hovedbok ({_fmt_nok(report.control_account_balance)}) stemmer på øret med "
            f"{open_items_count} {item_word} fordelt på {len(report.parties)} {party_word}."
        )
    else:
        summary = issues[0]

    check = ReconciliationCheck(
        code=code,
        title=title,
        status=status,
        accounts=accounts,
        gl_balance=report.control_account_balance,
        reference_balance=report.totals.closing_balance,
        difference=report.unallocated_balance,
        summary=summary,
        drilldown_href=href,
        drilldown_label=label,
        metrics=(
            DetailMetric(
                f"Saldo hovedbok ({', '.join(accounts)})",
                _fmt_nok(report.control_account_balance),
                report.control_account_balance,
            ),
            DetailMetric(
                "Sum åpne poster per part",
                _fmt_nok(report.totals.closing_balance),
                report.totals.closing_balance,
            ),
            DetailMetric(
                "Ufordelt differanse",
                _fmt_nok(report.unallocated_balance),
                report.unallocated_balance,
            ),
            DetailMetric("Forfalt beløp", _fmt_nok(overdue_total), overdue_total),
            DetailMetric("Antall åpne poster", str(open_items_count)),
        ),
        issues=tuple(issues),
    )
    return check, report


async def _year_vat_coding_diff(
    db: AsyncSession, company: Company, *, year: int, as_of: date
) -> Decimal:
    """Compare non-settlement 2700/2710/2711 postings against reportable tax-coded lines."""
    start = date(year, 1, 1)
    # Non-settlement postings on VAT accounts in [Jan 1, as_of].
    rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= start,
                Transaction.gl_posting_date <= as_of,
                Account.account_number.in_((OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, "2711")),
                *ledger_service.not_a_settlement(),
            )
            .group_by(Account.account_number)
        )
    ).all()
    gl_out = ZERO
    gl_in = ZERO
    for num, dr, cr in rows:
        d = Decimal(str(dr)).quantize(ORE)
        c = Decimal(str(cr)).quantize(ORE)
        if num == OUTPUT_VAT_ACCOUNT:
            gl_out += c - d
        else:
            gl_in += d - c

    # Reportable VAT lines in [Jan 1, as_of] via statutory.vat_report.
    report = await statutory.vat_report(db, company=company, start_date=start, end_date=as_of)
    return ((gl_out - gl_in) - report.net_vat).quantize(ORE)


async def _prior_vat_years(db: AsyncSession, company: Company, *, before_year: int) -> list[int]:
    """Distinct years strictly before ``before_year`` with posted VAT-account postings."""
    dates = await db.scalars(
        select(Transaction.gl_posting_date)
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .join(Account, Account.id == TransactionLine.account_id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.gl_posting_date < date(before_year, 1, 1),
            Account.account_number.in_((OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, "2711")),
        )
        .distinct()
    )
    return sorted({d.year for d in dates.all()})


async def _capped_term_melding(
    db: AsyncSession,
    company: Company,
    *,
    termin: Termin,
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
    as_of: date,
) -> melding_module.Melding:
    """Build a term's melding capped at ``min(termin.end, as_of)`` on ``gl_posting_date``."""
    end = min(termin.end, as_of)
    omvendt_terms = (
        []
        if naering.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
        else await mva_service.closed_omvendt_terms(db, company, termin.start, end)
    )
    if setup.is_split:
        split = await mva_service.taxed_lines_by_naering(db, company, termin.start, end, setup)
        lines = [
            line
            for day, cat, line in split
            if cat is naering.category
            and not mva_service._covered_by_closed_omvendt(day, line, omvendt_terms)
        ]
    else:
        raw = await mva_service.taxed_lines(db, company, termin.start, end)
        lines = [
            line
            for day, line in raw
            if not mva_service._covered_by_closed_omvendt(day, line, omvendt_terms)
        ]
    return melding_module.build(
        lines,
        termin=termin,
        category=naering.category,
        orgnr=company.orgnr,
    )


async def _load_closed_mva_filings(db: AsyncSession, company: Company) -> list[MvaFiling]:
    closing_statuses = tuple(s.value for s in FilingStatus if s.closes_term)
    return list(
        (
            await db.scalars(
                select(MvaFiling)
                .where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.status.in_(closing_statuses),
                )
                .options(selectinload(MvaFiling.elsewhere))
                .order_by(MvaFiling.id.desc())
            )
        ).all()
    )


def _linked_settlement_pks(chain: list[MvaFiling]) -> list[int]:
    pks: list[int] = []
    for filing in chain:
        if filing.settlement_transaction_pk is not None:
            pks.append(filing.settlement_transaction_pk)
        if filing.elsewhere is not None and filing.elsewhere.voucher_pk is not None:
            pks.append(filing.elsewhere.voucher_pk)
    return pks


async def _settlement_voucher_states_as_of(
    db: AsyncSession,
    company: Company,
    voucher_pks: list[int],
    *,
    as_of: date,
) -> tuple[set[int], set[int]]:
    """Return ``(active_as_of, posted_after_as_of)`` sets of linked settlement voucher PKs."""
    if not voucher_pks:
        return set(), set()
    rows = (
        await db.execute(
            select(
                Transaction.id,
                Transaction.gl_posting_date,
                Transaction.reverses_transaction_pk,
            )
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                or_(
                    Transaction.id.in_(voucher_pks),
                    Transaction.reverses_transaction_pk.in_(voucher_pks),
                ),
            )
        )
    ).all()
    orig_dates: dict[int, date] = {}
    reversed_as_of: set[int] = set()
    for tx_id, gl_date, rev_of in rows:
        if rev_of is None:
            orig_dates[int(tx_id)] = gl_date
        elif gl_date <= as_of:
            reversed_as_of.add(int(rev_of))
    active_as_of = {
        pk for pk, gl_date in orig_dates.items() if gl_date <= as_of and pk not in reversed_as_of
    }
    posted_after = {pk for pk, gl_date in orig_dates.items() if gl_date > as_of}
    return active_as_of, posted_after


async def _unlinked_settled_term_keys_as_of(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
) -> set[tuple[int, str, int, str]]:
    """Term keys with an unreversed tagged settlement voucher posted on or before ``as_of``."""
    rows = (
        await db.execute(
            select(
                Transaction.id,
                Transaction.source_document_id,
                Transaction.reverses_transaction_pk,
            )
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date <= as_of,
                Transaction.voucher_type == SETTLEMENT_VOUCHER_TYPE,
            )
        )
    ).all()
    reversed_pks = {int(rev) for _, _, rev in rows if rev is not None}
    keys: set[tuple[int, str, int, str]] = set()
    for tx_id, source_id, rev in rows:
        if rev is not None or int(tx_id) in reversed_pks:
            continue
        parsed = _parse_settlement_source_id(source_id)
        if parsed is not None:
            termin, cat = parsed
            keys.add((termin.year, termin.period_type.value, termin.index, cat.value))
    return keys


async def _expected_not_yet_due_2740_as_of(
    db: AsyncSession,
    company: Company,
    filings: list[MvaFiling],
    *,
    as_of: date,
    active_settlements_as_of: set[int],
    unlinked_settled_keys_as_of: set[tuple[int, str, int, str]],
) -> Decimal:
    """Expected unpaid 2740 balance as of ``as_of`` for settled, not-yet-due filings."""
    if not filings:
        return ZERO
    by_term: dict[tuple[int, str, int, str], list[MvaFiling]] = {}
    for filing in filings:
        key = (filing.year, filing.period_type, filing.period_index, filing.category)
        by_term.setdefault(key, []).append(filing)

    not_due_chains: list[list[MvaFiling]] = []
    for key, chain in by_term.items():
        latest = chain[0]
        termin = mva_service.termin_of_filing(latest)
        if termin.deadline(Meldingskategori(latest.category)) < as_of:
            continue
        linked = _linked_settlement_pks(chain)
        has_active_as_of = any(pk in active_settlements_as_of for pk in linked) or (
            key in unlinked_settled_keys_as_of
        )
        if has_active_as_of:
            not_due_chains.append(chain)
    if not not_due_chains:
        return ZERO

    # Order oldest term first to match payments chronologically, filtered to
    # gl_posting_date <= as_of so post-cutoff payments never distort historical checks.
    ordered_chains = sorted(
        (list(reversed(chain)) for chain in not_due_chains),
        key=lambda chain: mva_service.termin_of_filing(chain[0]).end,
    )
    earliest_end = mva_service.termin_of_filing(ordered_chains[0][0]).end
    reversed_sub = (
        select(Transaction.reverses_transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.gl_posting_date <= as_of,
            Transaction.reverses_transaction_pk.is_not(None),
        )
    )
    pay_rows = (
        await db.execute(
            select(
                Transaction.id,
                Transaction.gl_posting_date,
                func.sum(TransactionLine.debit),
                func.sum(TransactionLine.credit),
            )
            .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number == VAT_SETTLEMENT_ACCOUNT,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date > earliest_end,
                Transaction.gl_posting_date <= as_of,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.id.not_in(reversed_sub),
                *ledger_service.not_a_settlement(),
            )
            .group_by(Transaction.id, Transaction.gl_posting_date)
            .order_by(Transaction.gl_posting_date, Transaction.id)
        )
    ).all()
    moved = [
        (
            int(pk),
            gl_day,
            (
                (debit if isinstance(debit, Decimal) else Decimal(str(debit or ZERO)))
                - (credit if isinstance(credit, Decimal) else Decimal(str(credit or ZERO)))
            ).quantize(ORE),
        )
        for pk, gl_day, debit, credit in pay_rows
    ]
    used: set[int] = set()
    total_unpaid = ZERO
    for chain in ordered_chains:
        end = mva_service.termin_of_filing(chain[0]).end
        paid = ZERO
        for filing in chain:
            target = _payable_amount(filing)
            if target is None:
                continue
            due = target - paid
            if due == ZERO:
                continue
            for pk, gl_day, amt in moved:
                if pk not in used and gl_day > end and amt == due:
                    used.add(pk)
                    paid += amt
                    break
        latest_target = _payable_amount(chain[-1])
        if latest_target is not None:
            total_unpaid += latest_target - paid
    return total_unpaid.quantize(ORE)


async def _check_mva(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    bal_2700: Decimal,
    bal_2710: Decimal,
    bal_2711: Decimal,
    bal_2740: Decimal,
) -> tuple[ReconciliationCheck, MvaCheckDetails]:
    net_vat_gl = (bal_2700 - (bal_2710 + bal_2711) + bal_2740).quantize(ORE)
    vat_accounts = (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, "2711", VAT_SETTLEMENT_ACCOUNT)

    if not vatstatus.was_registered_during(company, date(year, 1, 1), as_of):
        has_balance = any(v != ZERO for v in (bal_2700, bal_2710, bal_2711, bal_2740))
        details = MvaCheckDetails(
            vat_registered=False,
            balance_2700=bal_2700,
            balance_2710=bal_2710,
            balance_2711=bal_2711,
            balance_2740=bal_2740,
            net_vat_gl=net_vat_gl,
            expected_open_2740=ZERO,
            coding_difference=net_vat_gl if has_balance else ZERO,
            terms=(),
        )
        if not has_balance:
            return (
                ReconciliationCheck(
                    code="mva",
                    title="Merverdiavgift (2700-2740)",
                    status="ikke_relevant",
                    accounts=vat_accounts,
                    gl_balance=ZERO,
                    reference_balance=ZERO,
                    difference=ZERO,
                    summary="Selskapet er ikke mva-registrert og har ingen saldo på mva-kontoene.",
                    drilldown_href="/mva/",
                    drilldown_label="Gå til MVA-melding",
                    metrics=(DetailMetric("Mva-registrering", "Ikke registrert"),),
                ),
                details,
            )
        issue = (
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret, men har bokført "
            f"saldo på mva-kontoene (netto {_fmt_nok(net_vat_gl)})."
        )
        return (
            ReconciliationCheck(
                code="mva",
                title="Merverdiavgift (2700-2740)",
                status="avvik",
                accounts=vat_accounts,
                gl_balance=net_vat_gl,
                reference_balance=ZERO,
                difference=net_vat_gl,
                summary=issue,
                drilldown_href="/mva/",
                drilldown_label="Kontroller MVA-kontoer",
                metrics=(
                    DetailMetric("2700 Utgående mva", _fmt_nok(bal_2700), bal_2700),
                    DetailMetric("2710/2711 Inngående mva", _fmt_nok(bal_2710 + bal_2711)),
                    DetailMetric("2740 Oppgjørskonto mva", _fmt_nok(bal_2740), bal_2740),
                ),
                issues=(issue,),
            ),
            details,
        )

    setup = await naering_module.load(db, company)
    earliest = await mva_reconciliation._earliest_posting_date(db, company)
    closed_filings = await _load_closed_mva_filings(db, company)
    filings_by_term: dict[tuple[int, str, int, str], list[MvaFiling]] = defaultdict(list)
    all_linked_pks: list[int] = []
    for filing in closed_filings:
        key = (filing.year, filing.period_type, filing.period_index, filing.category)
        filings_by_term[key].append(filing)
        if filing.settlement_transaction_pk is not None:
            all_linked_pks.append(filing.settlement_transaction_pk)
        if filing.elsewhere is not None and filing.elsewhere.voucher_pk is not None:
            all_linked_pks.append(filing.elsewhere.voucher_pk)

    active_settlements_as_of, posted_after_as_of = await _settlement_voucher_states_as_of(
        db, company, all_linked_pks, as_of=as_of
    )
    unlinked_settled_keys = await _unlinked_settled_term_keys_as_of(db, company, as_of=as_of)

    def _term_unsettled_as_of(
        termin: Termin, category: Meldingskategori, *, is_closed: bool
    ) -> bool:
        key = (termin.year, termin.period_type.value, termin.index, category.value)
        if not is_closed:
            return key not in unlinked_settled_keys
        # A closed term settled strictly AFTER as_of was still unsettled on
        # 2700/2710/2711 as of as_of (mirroring the gl_posting_date <= as_of GL).
        matching_chains = [
            chain
            for k, chain in filings_by_term.items()
            if k[:3] == key[:3] and (k[3] == key[3] or not setup.is_split)
        ]
        linked = [pk for chain in matching_chains for pk in _linked_settlement_pks(chain)]
        if any(pk in active_settlements_as_of for pk in linked) or key in unlinked_settled_keys:
            return False
        return bool(linked and all(pk in posted_after_as_of for pk in linked))

    term_rows: list[MvaTermRow] = []
    unfiled_ended: list[str] = []
    changed_after_filing: list[str] = []
    expected_unsettled_vat = ZERO

    # Include unsettled prior-year termins so cumulative 2700/2710/2711 balances
    # stay reconciled (gl_balance - reference_balance == difference) across year boundaries.
    prior_years = await _prior_vat_years(db, company, before_year=year)
    for prior_yr in prior_years:
        for naering in setup.all:
            chosen = await mva_service.effective_naering_for_year(
                db, company, naering, setup, prior_yr
            )
            prior_summaries = await mva_service.year_overview(
                db, company, prior_yr, naering=chosen, setup=setup
            )
            for item in prior_summaries:
                if item.termin.start > as_of:
                    continue
                booked_net = (
                    item.melding.booked_output_vat - item.melding.booked_input_vat
                ).quantize(ORE)
                if _term_unsettled_as_of(item.termin, chosen.category, is_closed=item.closed):
                    expected_unsettled_vat += booked_net
                if not item.closed and booked_net != ZERO:
                    unfiled_ended.append(item.termin.label)

    for naering in setup.all:
        chosen = await mva_service.effective_naering_for_year(db, company, naering, setup, year)
        summaries = await mva_service.year_overview(db, company, year, naering=chosen, setup=setup)
        for item in summaries:
            is_ended = item.termin.end <= as_of
            if item.termin.start > as_of:
                effective_melding = None
                booked_net = ZERO
                fastsatt_mva = ZERO
            elif not is_ended:
                effective_melding = await _capped_term_melding(
                    db,
                    company,
                    termin=item.termin,
                    naering=chosen,
                    setup=setup,
                    as_of=as_of,
                )
                booked_net = (
                    effective_melding.booked_output_vat - effective_melding.booked_input_vat
                ).quantize(ORE)
                fastsatt_mva = effective_melding.fastsatt_merverdiavgift
            else:
                effective_melding = item.melding
                booked_net = (
                    item.melding.booked_output_vat - item.melding.booked_input_vat
                ).quantize(ORE)
                fastsatt_mva = item.melding.fastsatt_merverdiavgift

            term_rows.append(
                MvaTermRow(
                    termin_index=item.termin.index,
                    label=item.termin.label,
                    naering=chosen.category.value,
                    end_date=item.termin.end,
                    is_ended=is_ended,
                    closed=item.closed,
                    changed_since_filed=item.changed_since_filed,
                    fastsatt_mva=fastsatt_mva,
                )
            )
            if item.changed_since_filed:
                changed_after_filing.append(item.termin.label)
            if item.termin.start <= as_of and _term_unsettled_as_of(
                item.termin, chosen.category, is_closed=item.closed
            ):
                expected_unsettled_vat += booked_net
            if is_ended and not item.closed:
                has_term_activity = effective_melding is not None and (
                    effective_melding.booked_output_vat != ZERO
                    or effective_melding.booked_input_vat != ZERO
                )
                active_by_date = earliest is not None and item.termin.end >= earliest
                if has_term_activity or active_by_date:
                    unfiled_ended.append(item.termin.label)

    expected_open_2740 = await _expected_not_yet_due_2740_as_of(
        db,
        company,
        closed_filings,
        as_of=as_of,
        active_settlements_as_of=active_settlements_as_of,
        unlinked_settled_keys_as_of=unlinked_settled_keys,
    )
    unexpected_2740 = (bal_2740 - expected_open_2740).quantize(ORE)
    coding_diff = await _year_vat_coding_diff(db, company, year=year, as_of=as_of)
    open_vat_gl = (bal_2700 - (bal_2710 + bal_2711)).quantize(ORE)
    unsettled_diff = (open_vat_gl - expected_unsettled_vat).quantize(ORE)

    issues: list[str] = []
    if unfiled_ended:
        issues.append(
            f"{len(unfiled_ended)} avsluttet(e) mva-termin(er) mangler levert melding: "
            + ", ".join(unfiled_ended)
            + "."
        )
    if changed_after_filing:
        issues.append(
            "Bokføringen er endret etter innsending for: " + ", ".join(changed_after_filing) + "."
        )
    if coding_diff != ZERO:
        issues.append(
            f"Avvik på {_fmt_nok(coding_diff)} mellom mva-kontoer (2700/2710/2711) og "
            "mva-kodede linjer i perioden (sjekk direkte manuelle føringer uten mva-kode)."
        )
    elif unsettled_diff != ZERO:
        issues.append(
            f"Konto 2700/2710/2711 har uavklart saldo på {_fmt_nok(unsettled_diff)} som ikke "
            f"stemmer med åpne mva-terminer per {as_of:%d.%m.%Y}."
        )
    if unexpected_2740 != ZERO:
        issues.append(
            f"Konto 2740 Oppgjørskonto mva har åpen saldo {_fmt_nok(bal_2740)} som avviker med "
            f"{_fmt_nok(unexpected_2740)} fra ikke-forfalte leverte mva-meldinger."
        )

    reference_vat = (expected_unsettled_vat + expected_open_2740).quantize(ORE)
    total_diff = (net_vat_gl - reference_vat).quantize(ORE)
    status: CheckStatus = "avstemt" if not issues else "avvik"
    filed_count = sum(1 for t in term_rows if t.closed)
    ended_count = sum(1 for t in term_rows if t.is_ended)

    if status == "avstemt":
        summary = (
            f"Mva-kontoene stemmer med mva-meldingene ({filed_count} av {ended_count} "
            f"avsluttede terminer levert, 2740 saldo {_fmt_nok(bal_2740)})."
        )
    else:
        summary = issues[0]

    details = MvaCheckDetails(
        vat_registered=True,
        balance_2700=bal_2700,
        balance_2710=bal_2710,
        balance_2711=bal_2711,
        balance_2740=bal_2740,
        net_vat_gl=net_vat_gl,
        expected_open_2740=expected_open_2740,
        coding_difference=coding_diff,
        terms=tuple(term_rows),
    )
    check = ReconciliationCheck(
        code="mva",
        title="Merverdiavgift (2700-2740)",
        status=status,
        accounts=vat_accounts,
        gl_balance=net_vat_gl,
        reference_balance=reference_vat,
        difference=total_diff,
        summary=summary,
        drilldown_href="/mva/",
        drilldown_label="Gå til MVA-melding",
        metrics=(
            DetailMetric("2700 Utgående mva", _fmt_nok(bal_2700), bal_2700),
            DetailMetric(
                "2710/2711 Inngående mva",
                _fmt_nok(bal_2710 + bal_2711),
                bal_2710 + bal_2711,
            ),
            DetailMetric("2740 Oppgjørskonto mva", _fmt_nok(bal_2740), bal_2740),
            DetailMetric("Leverte terminer", f"{filed_count} av {ended_count} avsluttede"),
            DetailMetric("Kodeavvik i perioden", _fmt_nok(coding_diff), coding_diff),
        ),
        issues=tuple(issues),
    )
    return check, details
