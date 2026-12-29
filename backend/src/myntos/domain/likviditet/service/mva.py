"""Upcoming and overdue MVA settlement projections for liquidity forecasting."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.chart import (
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.likviditet.service.types import (
    _MVA_OVERDUE_LOOKBACK_DAYS,
    CATEGORY_LABELS,
    CashForecastEvent,
    ForecastCategory,
    _to_decimal,
)
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva._unlinked_settlement import _parse_settlement_source_id
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.payments import _payable_amount
from myntos.domain.mva.periods import Termin, termin_for


async def _split_settled_vat_as_of(
    db: AsyncSession,
    company: Company,
    *,
    filings: list[MvaFiling],
    as_of: date,
) -> dict[tuple[int, str, int, str], Decimal]:
    """Net VAT moved off 2700/2710/2711 per term key on or before ``as_of``."""
    term_by_tx_pk: dict[int, tuple[int, str, int, str]] = {}
    for filing in filings:
        key = (filing.year, filing.period_type, filing.period_index, filing.category)
        if filing.settlement_transaction_pk is not None:
            term_by_tx_pk[filing.settlement_transaction_pk] = key
        if filing.elsewhere is not None and filing.elsewhere.voucher_pk is not None:
            term_by_tx_pk[filing.elsewhere.voucher_pk] = key

    linked_pks = sorted(term_by_tx_pk)
    conds = [Transaction.voucher_type == SETTLEMENT_VOUCHER_TYPE]
    if linked_pks:
        conds.append(Transaction.id.in_(linked_pks))
        conds.append(Transaction.reverses_transaction_pk.in_(linked_pks))

    rows = (
        await db.execute(
            select(
                Transaction.id,
                Transaction.reverses_transaction_pk,
                Transaction.source_document_id,
                Account.account_number,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date <= as_of,
                Account.account_number.in_(
                    (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT)
                ),
                or_(*conds),
            )
        )
    ).all()

    settled_by_term: dict[tuple[int, str, int, str], Decimal] = defaultdict(lambda: ZERO)
    for tx_id, rev_of, source_id, acc_no, raw_dr, raw_cr in rows:
        term_key: tuple[int, str, int, str] | None = term_by_tx_pk.get(int(tx_id))
        if term_key is None and rev_of is not None:
            term_key = term_by_tx_pk.get(int(rev_of))
        if term_key is None:
            parsed = _parse_settlement_source_id(source_id)
            if parsed is not None:
                termin, cat = parsed
                term_key = (termin.year, termin.period_type.value, termin.index, cat.value)
        if term_key is None:
            continue
        dr = _to_decimal(raw_dr)
        cr = _to_decimal(raw_cr)
        if acc_no == OUTPUT_VAT_ACCOUNT:
            settled_by_term[term_key] += dr - cr
        else:
            settled_by_term[term_key] -= cr - dr
    return settled_by_term


def _emit_2740_event(
    *,
    due_date: date,
    ref_label: str,
    alloc: Decimal,
    as_of: date,
    horizon_end: date,
    upcoming: list[CashForecastEvent],
    overdue: list[CashForecastEvent],
) -> None:
    if alloc == ZERO or due_date > horizon_end:
        return
    is_overdue = due_date < as_of
    desc = (
        f"Ubetalt mva på oppgjørskonto 2740 ({ref_label})"
        if alloc > ZERO
        else f"Mva til gode på oppgjørskonto 2740 ({ref_label})"
    )
    event = CashForecastEvent(
        event_date=due_date,
        category=ForecastCategory.MVA,
        category_label=CATEGORY_LABELS[ForecastCategory.MVA],
        description=desc,
        counterparty="Skatteetaten",
        reference="Konto 2740",
        amount=-alloc,
        is_projected=False,
        is_overdue=is_overdue,
        source_route="/mva/",
    )
    if is_overdue:
        overdue.append(event)
    else:
        upcoming.append(event)


async def _allocate_2740_events(
    db: AsyncSession,
    company: Company,
    *,
    setup: naering_module.Naeringer,
    filings: list[MvaFiling],
    owed_2740: Decimal,
    last_2740_date: date | None,
    as_of: date,
    horizon_end: date,
    upcoming: list[CashForecastEvent],
    overdue: list[CashForecastEvent],
) -> None:
    """Allocate unpaid ``owed_2740`` backwards across settled terms as of ``as_of``."""
    by_term: dict[tuple[int, str, int, str], list[MvaFiling]] = {}
    term_by_tx_pk: dict[int, tuple[int, str, int, str]] = {}
    for filing in filings:
        key = (filing.year, filing.period_type, filing.period_index, filing.category)
        by_term.setdefault(key, []).append(filing)
        if filing.settlement_transaction_pk is not None:
            term_by_tx_pk[filing.settlement_transaction_pk] = key
        if filing.elsewhere is not None and filing.elsewhere.voucher_pk is not None:
            term_by_tx_pk[filing.elsewhere.voucher_pk] = key

    linked_pks = sorted(term_by_tx_pk)
    conds = [Transaction.voucher_type == SETTLEMENT_VOUCHER_TYPE]
    if linked_pks:
        conds.append(Transaction.id.in_(linked_pks))
        conds.append(Transaction.reverses_transaction_pk.in_(linked_pks))

    # Read actual 2740 settlement movements posted on or before as_of so
    # settlements posted after as_of never mask overdue prior terms.
    settle_rows = (
        await db.execute(
            select(
                Transaction.id,
                Transaction.reverses_transaction_pk,
                Transaction.gl_posting_date,
                Transaction.source_document_id,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date <= as_of,
                Account.account_number == VAT_SETTLEMENT_ACCOUNT,
                or_(*conds),
            )
        )
    ).all()

    settled_2740_by_key: dict[tuple[int, str, int, str], Decimal] = defaultdict(lambda: ZERO)
    unlinked_by_termin: dict[tuple[Termin, Meldingskategori], Decimal] = defaultdict(lambda: ZERO)
    for tx_id, rev_of, gl_day, source_id, raw_dr, raw_cr in settle_rows:
        moved = _to_decimal(raw_cr) - _to_decimal(raw_dr)
        term_key: tuple[int, str, int, str] | None = term_by_tx_pk.get(int(tx_id))
        if term_key is None and rev_of is not None:
            term_key = term_by_tx_pk.get(int(rev_of))
        if term_key is not None:
            settled_2740_by_key[term_key] += moved
            continue
        parsed = _parse_settlement_source_id(source_id)
        if parsed is not None:
            termin, cat = parsed
            parsed_key = (termin.year, termin.period_type.value, termin.index, cat.value)
            if parsed_key in by_term:
                settled_2740_by_key[parsed_key] += moved
            else:
                unlinked_by_termin[(termin, cat)] += moved
        else:
            fallback_term = termin_for(setup.main.period_type, gl_day)
            unlinked_by_termin[(fallback_term, setup.main.category)] += moved

    # Pass 1: settled terms with confirmed 2740 settlement movements <= as_of.
    # Sort newest due date first for backwards allocation (matching AGA 2770).
    buckets: list[tuple[date, date, str, Decimal]] = []
    terms_with_linked_vouchers: set[tuple[int, str, int, str]] = set()
    for key, chain in by_term.items():
        latest = chain[0]
        if any(
            f.settlement_transaction_pk is not None
            or (f.elsewhere is not None and f.elsewhere.voucher_pk is not None)
            for f in chain
        ):
            terms_with_linked_vouchers.add(key)
        settled_amt = quantize_money(settled_2740_by_key.get(key, ZERO))
        if settled_amt == ZERO:
            continue
        filing_termin = mva_service.termin_of_filing(latest)
        due_date = latest.payment_due or filing_termin.deadline(Meldingskategori(latest.category))
        buckets.append((due_date, filing_termin.end, filing_termin.label, settled_amt))

    for (termin, cat), settled_amt in unlinked_by_termin.items():
        q_amt = quantize_money(settled_amt)
        if q_amt != ZERO:
            buckets.append((termin.deadline(cat), termin.end, termin.label, q_amt))

    remaining = quantize_money(owed_2740)

    def _consume(candidates: list[tuple[date, date, str, Decimal]]) -> None:
        nonlocal remaining
        for due_date, _end, label, term_amt in sorted(
            candidates, key=lambda item: (item[0], item[1]), reverse=True
        ):
            if remaining == ZERO:
                break
            if remaining > ZERO and term_amt > ZERO:
                alloc = min(remaining, term_amt)
            elif remaining < ZERO and term_amt < ZERO:
                alloc = -min(-remaining, -term_amt)
            else:
                continue
            remaining = quantize_money(remaining - alloc)
            _emit_2740_event(
                due_date=due_date,
                ref_label=label,
                alloc=alloc,
                as_of=as_of,
                horizon_end=horizon_end,
                upcoming=upcoming,
                overdue=overdue,
            )

    _consume(buckets)

    # Pass 2: if a manual/opening 2740 balance remains, allocate backwards across
    # closed filings without linked settlement vouchers whose term ended <= as_of.
    if remaining != ZERO:
        unlinked_filing_buckets: list[tuple[date, date, str, Decimal]] = []
        for key, chain in by_term.items():
            if key in terms_with_linked_vouchers or settled_2740_by_key.get(key, ZERO) != ZERO:
                continue
            latest = chain[0]
            filing_termin = mva_service.termin_of_filing(latest)
            if filing_termin.end > as_of:
                continue
            expected = _payable_amount(latest)
            if expected is None or expected == ZERO:
                continue
            due_date = latest.payment_due or filing_termin.deadline(
                Meldingskategori(latest.category)
            )
            unlinked_filing_buckets.append(
                (due_date, filing_termin.end, filing_termin.label, quantize_money(expected))
            )
        _consume(unlinked_filing_buckets)

    if remaining != ZERO:
        ref_date = last_2740_date or as_of
        fallback_termin = termin_for(setup.main.period_type, ref_date)
        due_date = fallback_termin.deadline(setup.main.category)
        _emit_2740_event(
            due_date=due_date,
            ref_label=fallback_termin.label,
            alloc=remaining,
            as_of=as_of,
            horizon_end=horizon_end,
            upcoming=upcoming,
            overdue=overdue,
        )


async def _mva_events(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    horizon_end: date,
) -> tuple[list[CashForecastEvent], list[CashForecastEvent]]:
    """Project net MVA payable/refundable from unsettled open periods and unpaid 2740."""
    if not company.vat_registered and company.vat_registered_until is None:
        return [], []

    setup = await naering_module.load(db, company)
    # Include as_of.year - 2 so Termin 6 (due Feb 10) and annual / primærnæring MVA
    # (due Mar 10 / Apr 10) remain visible inside the 365-day overdue window in Jan-Apr.
    years = sorted({as_of.year - 2, as_of.year - 1, as_of.year, horizon_end.year})
    overdue_cutoff = as_of - timedelta(days=_MVA_OVERDUE_LOOKBACK_DAYS)
    range_start = date(years[0], 1, 1)

    upcoming: list[CashForecastEvent] = []
    overdue: list[CashForecastEvent] = []

    closing_statuses = [s.value for s in FilingStatus if s.closes_term]
    closed_filings = list(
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

    # 4A. Unsettled open periods on 2700 / 2710 / 2711, strictly capped at <= as_of
    # so 4A and 4B share the exact same gl_posting_date <= as_of cutoff.
    if not setup.is_split:
        vat_rows = (
            await db.execute(
                select(
                    Transaction.gl_posting_date,
                    Account.account_number,
                    TransactionLine.debit,
                    TransactionLine.credit,
                )
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(Account, Account.id == TransactionLine.account_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Account.account_number.in_(
                        (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT)
                    ),
                    Transaction.gl_posting_date >= range_start,
                    Transaction.gl_posting_date <= as_of,
                )
            )
        ).all()

        # Bucket posted 2700/2710/2711 net liability per (year, period_index) in one pass.
        net_by_termin: dict[tuple[int, int], Decimal] = defaultdict(lambda: ZERO)
        for posting_date, acc_no, raw_debit, raw_credit in vat_rows:
            t = termin_for(setup.main.period_type, posting_date)
            debit = _to_decimal(raw_debit)
            credit = _to_decimal(raw_credit)
            if acc_no == OUTPUT_VAT_ACCOUNT:
                net_by_termin[(t.year, t.index)] += credit - debit
            else:
                net_by_termin[(t.year, t.index)] -= debit - credit

        for year in years:
            for termin in setup.main.terminer(year):
                if termin.start > as_of:
                    continue
                if not vatstatus.was_registered_during(company, termin.start, termin.end):
                    continue
                deadline = termin.deadline(setup.main.category)
                if deadline > horizon_end or deadline < overdue_cutoff:
                    continue
                net = quantize_money(net_by_termin.get((termin.year, termin.index), ZERO))
                if net == ZERO:
                    continue
                is_overdue = deadline < as_of
                desc = (
                    f"MVA-oppgjør {termin.label}" if net > ZERO else f"MVA til gode {termin.label}"
                )
                event = CashForecastEvent(
                    event_date=deadline,
                    category=ForecastCategory.MVA,
                    category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                    description=desc,
                    counterparty="Skatteetaten",
                    reference=termin.label,
                    amount=-net,
                    is_projected=True,
                    is_overdue=is_overdue,
                    source_route="/mva/",
                )
                if is_overdue:
                    overdue.append(event)
                else:
                    upcoming.append(event)
    else:
        split_lines = await mva_service.taxed_lines_by_naering(
            db, company, range_start, as_of, setup
        )
        omvendt_terms = await mva_service.closed_omvendt_terms(db, company, range_start, as_of)
        settled_by_term = await _split_settled_vat_as_of(
            db, company, filings=closed_filings, as_of=as_of
        )
        for naering in setup.all:
            for year in years:
                for termin in naering.terminer(year):
                    if termin.start > as_of:
                        continue
                    if not vatstatus.was_registered_during(company, termin.start, termin.end):
                        continue
                    deadline = termin.deadline(naering.category)
                    if deadline > horizon_end or deadline < overdue_cutoff:
                        continue
                    effective_end = min(termin.end, as_of)
                    term_lines = [
                        line
                        for day, category, line in split_lines
                        if category is naering.category
                        and termin.start <= day <= effective_end
                        and (
                            naering.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
                            or not mva_service._covered_by_closed_omvendt(day, line, omvendt_terms)
                        )
                    ]
                    melding = melding_module.build(
                        term_lines,
                        termin=termin,
                        category=naering.category,
                        orgnr=company.orgnr,
                    )
                    booked_net = melding.booked_output_vat - melding.booked_input_vat
                    term_key = (
                        termin.year,
                        termin.period_type.value,
                        termin.index,
                        naering.category.value,
                    )
                    net = quantize_money(booked_net - settled_by_term.get(term_key, ZERO))
                    if net == ZERO:
                        continue
                    is_overdue = deadline < as_of
                    desc = (
                        f"MVA-oppgjør {termin.label} ({naering.label.lower()})"
                        if net > ZERO
                        else f"MVA til gode {termin.label} ({naering.label.lower()})"
                    )
                    event = CashForecastEvent(
                        event_date=deadline,
                        category=ForecastCategory.MVA,
                        category_label=CATEGORY_LABELS[ForecastCategory.MVA],
                        description=desc,
                        counterparty="Skatteetaten",
                        reference=termin.label,
                        amount=-net,
                        is_projected=True,
                        is_overdue=is_overdue,
                        source_route="/mva/",
                    )
                    if is_overdue:
                        overdue.append(event)
                    else:
                        upcoming.append(event)

    # 4B. Already-settled unpaid balance on 2740 Oppgjørskonto mva (<= as_of).
    settled_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
                func.max(Transaction.gl_posting_date),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date <= as_of,
                Account.account_number == VAT_SETTLEMENT_ACCOUNT,
            )
        )
    ).one()
    owed_2740 = _to_decimal(settled_row[1]) - _to_decimal(settled_row[0])
    last_2740_date: date | None = settled_row[2]

    if owed_2740 != ZERO:
        await _allocate_2740_events(
            db,
            company,
            setup=setup,
            filings=closed_filings,
            owed_2740=owed_2740,
            last_2740_date=last_2740_date,
            as_of=as_of,
            horizon_end=horizon_end,
            upcoming=upcoming,
            overdue=overdue,
        )

    return upcoming, overdue
